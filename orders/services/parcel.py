"""
The parcel charge: the one rule, used by the bill and copied by the screens.

A dish is packed when it is ticked "Pack as Takeaway" (OrderItem.is_takeaway)
or when the whole order is packed with the Parcel button (Order.packed). Every
packed dish pays its packing:

  * a dish with its own parcel charge (MenuItem.parcel_charge): that, for
    each one;
  * any other dish: the outlet's charge for each one when the outlet charges
    per item; when it charges once per order, that one charge, once, for all
    such dishes together.

The amount is locked when the dish is packed, the way its price is locked when
it is ordered: the per-unit charge on the line (OrderItem.parcel_each, 0 when
the outlet's once-per-order charge covers it) and the once-per-order charge on
the order (Order.parcel_flat). A change to the settings later never changes a
dish already packed. Order.recalculate_totals() works the charge out from the
live lines every time the bill is totalled (price_packing below), so it rises
when a packed dish is added, falls when one is voided, and needs nothing from
the screen that added the dish.

Before 30 Nov 2026 the Parcel button was the only way to charge: it charged
every dish in the order once, at the moment it was pressed, and never changed
after (a dish added later paid nothing), and "Pack as Takeaway" charged
nothing at all. A bill whose charge was given as one amount (those bills, and
the golden test bills) has Order.parcel_fixed set and keeps its amount.

A billing screen shows the charge before the order exists with its own copy
of this rule (static/js/billing/parcel.js); orders/tests/test_parcel_parity.py
holds the two equal on random carts and on a real billing page.
"""
from decimal import Decimal

from core.money import rupees

ZERO = Decimal("0")


def _money(value):
    return Decimal(str(value or 0))


def unit_charge(own, rate, per_item):
    """The packing charge for one of a dish: its own when it has one, else
    the outlet's per-item rate, else 0 (the outlet's once-per-order charge
    covers it)."""
    own = _money(own)
    if own > 0:
        return own
    return _money(rate) if per_item else ZERO


def flat_charge(rate, per_item):
    """The outlet's once-per-order charge: its rate when it charges once per
    order, else 0."""
    return ZERO if per_item else _money(rate)


def parcel_charge(lines, flat):
    """The charge for an order's packed live dishes.

    ``lines`` is (per-unit charge, quantity) for each packed dish that is not
    voided; ``flat`` the order's once-per-order charge (0 or None for none),
    paid once when any of those dishes is covered by it (a unit charge of 0).
    """
    lines = [(_money(unit), int(quantity)) for unit, quantity in lines]
    total = sum((unit * quantity for unit, quantity in lines), ZERO)
    flat = _money(flat)
    if flat > 0 and any(unit == 0 and quantity > 0 for unit, quantity in lines):
        total += flat
    return total


def pays_packing(order, item):
    """This dish pays the parcel charge: its own tick, or the Parcel button.
    (An app or takeaway order goes out packed without paying it:
    order_goes_packed below is the kitchen's question.)"""
    return bool(order.packed or item.is_takeaway)


def price_packing(order, live_items):
    """Lock the packing charge on every packed dish that has none yet, take
    it off a dish no longer packed, and return the order's parcel charge.
    Sets order.parcel_flat and order.parcel_gst_rate; saves the lines it
    changes, never the order (recalculate_totals saves it)."""
    from orders.models import OrderItem

    outlet = order.outlet
    rate, per_item = outlet.parcel_charge_amount, outlet.parcel_charge_per_item
    changed = []
    packed = []
    for item in live_items:
        if pays_packing(order, item):
            if item.parcel_each is None:
                own = item.menu_item.parcel_charge if item.menu_item_id else None
                item.parcel_each = unit_charge(own, rate, per_item)
                changed.append(item)
            packed.append(item)
        elif item.parcel_each is not None:
            item.parcel_each = None
            changed.append(item)
    if changed:
        OrderItem.objects.bulk_update(changed, ["parcel_each"])

    covered = any(item.parcel_each == 0 for item in packed)
    if not covered:
        order.parcel_flat = None
    elif order.parcel_flat is None:
        order.parcel_flat = flat_charge(rate, per_item)

    amount = parcel_charge(((item.parcel_each, item.quantity) for item in packed), order.parcel_flat)
    if amount > 0 and order.parcel_gst_rate is None:
        # Copied once, so a later change to the setting never changes this bill.
        order.parcel_gst_rate = outlet.parcel_gst_rate
    elif amount == 0:
        order.parcel_gst_rate = None
    return amount


# ── What the kitchen packs ────────────────────────────────────────────────
#
# The charge above is money: what the guest pays for packing, by the ticks and
# the button. What goes out packed is the kitchen's question, and has one more
# case: an order that leaves the restaurant by its nature (a takeaway, a
# delivery app, the website) is packed whatever the bill charges for it (an
# app charges its own packing). Every KOT, the kitchen screen and every list
# of an order's dishes read these, so the kitchen and the floor can never see
# different answers. Until 1 Dec 2026 none of them showed it: a dish ticked
# "Pack as Takeaway" reached the bill and stopped there.

PARCEL = "PARCEL"


def packed_sources():
    """The order sources whose every dish leaves packed: a takeaway, the
    website, and every delivery app (Order.OPERATOR_SOURCES, so an app added
    there is packed without a second list to keep)."""
    from orders.models import Order
    return ("takeaway", "web") + tuple(Order.OPERATOR_SOURCES)


def order_goes_packed(order):
    """Every dish on this order leaves packed: the Parcel button, or its source."""
    return bool(order.packed) or order.source in packed_sources()


def dish_goes_packed(order, item):
    """This dish leaves packed: its own tick, or the whole order."""
    return bool(item.is_takeaway) or order_goes_packed(order)


def parcel_banner(order):
    """The kitchen's banner for an order whose every dish leaves packed:
    "PARCEL", with the app's name for an app or website order ("PARCEL -
    ZOMATO"), so the cook knows whose bag it goes in; None for any other
    order (its packed dishes are marked one by one)."""
    if not order_goes_packed(order):
        return None
    if order.source in packed_sources() and order.source != "takeaway":
        return f"{PARCEL} - {order.get_source_display().upper()}"
    return PARCEL


def parcel_state(order):
    """What a billing screen is told about an order's parcel charge: whether
    the whole order is packed (the button), the charge, and whether the
    outlet's once-per-order charge is already in it (so the screen adds it
    for a newly packed dish only when it is not)."""
    flat = order.parcel_flat or ZERO
    return {
        "parcel_on": bool(order.packed),
        "parcel_amount": float(order.parcel_surcharge or 0),
        "parcel_flat_paid": flat > 0,
    }


def offer_text(outlet):
    """The parcel button's words: "Add Parcel ₹2.50/item", "Add Parcel ₹20 flat",
    or "Add Parcel" when only some dishes have a charge of their own."""
    amount = outlet.parcel_charge_amount or 0
    if not amount:
        return "Add Parcel"
    each = "/item" if outlet.parcel_charge_per_item else " flat"
    return f"Add Parcel {rupees(amount)}{each}"


def offered(outlet):
    """Whether a billing screen offers the parcel charge: the outlet charges
    one, or a dish has its own."""
    from menu.models import MenuItem
    if outlet.parcel_charge_amount:
        return True
    return MenuItem.objects.filter(outlet=outlet, parcel_charge__gt=0).exists()
