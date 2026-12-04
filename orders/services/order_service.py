# orders/services/order_service.py
from decimal import Decimal
from django.db import transaction, IntegrityError
from django.utils import timezone

from orders.models import Order, OrderItem, OrderItemModifier
from menu.models import MenuItem
from menu.services.dish_options import PickRefused, checked_picks

from orders.services.discount_policy import check_within_limit, read_discount, read_reason
from orders.exceptions import OrderError, CartError, MenuItemError, ModifierError
from orders.services.cart_limits import (
    QuantityError,
    GUEST_MAX_CART_LINES, GUEST_MAX_LINE_QUANTITY, MAX_CART_LINES, MAX_LINE_QUANTITY,
    MAX_MODIFIERS_PER_LINE, MAX_NOTE_LENGTH, line_quantity,
)
from orders.services.event_service import log_event
from orders.services.inventory_service import check_inventory_availability
from orders.services.item_notes import note_without_modifiers
from orders.services.tax_service import tax_snapshot_for


# -------------------------------------------------
# GET OR CREATE OPEN ORDER (SAFE FOR CONCURRENCY)
# -------------------------------------------------

def get_or_create_open_order(user, table, tenant=None, outlet=None):
    """
    "Open" here means the table's active, still-editable order, whether it's
    genuinely open or already at the billing stage -- matches the same
    ("open", "billing") allowance create_order's order_id-explicit branch
    already uses. A "billing" order used to be invisible to this lookup, so
    trying to add one more item for an already-billed table silently created
    a second, separate order instead of adding to the one being paid, and
    unconditionally reset the table back to "ordering" even though it was
    correctly "billing". Only status="paid"/"closed"/"cancelled" (a settled
    table, next customer) should still fall through to creating fresh.
    """

    t = tenant or user.tenant
    o = outlet or user.outlet

    try:
        return Order.objects.get(
            tenant=t,
            outlet=o,
            table=table,
            status__in=["open", "billing"],
        )

    except Order.DoesNotExist:

        try:
            with transaction.atomic():
                order = Order.objects.create(
                    tenant=t,
                    outlet=o,
                    table=table,
                    created_by=user,
                    status="open"
                )

                log_event(
                    order,
                    "order_created",
                    user,
                    {
                        "table": table.name if table else "takeaway"
                    }
                )

                if table:
                    table.state = "ordering"
                    table.save(update_fields=["state"])

                return order

        except IntegrityError:
            # Another terminal created it simultaneously: fetch the winner.
            return Order.objects.get(
                tenant=t,
                outlet=o,
                table=table,
                status__in=["open", "billing"],
            )


# -------------------------------------------------
# ADD ITEMS TO ORDER
# -------------------------------------------------

@transaction.atomic
def add_items_to_order(user, order, cart_items, tenant=None, outlet=None):

    t = tenant or (user.tenant if user else order.tenant)
    o = outlet or (user.outlet if user else order.outlet)

    # Lock order row to prevent simultaneous updates
    order = (
        Order.objects
        .select_for_update()
        .get(id=order.id)
    )

    if order.status not in ["open", "billing"]:
        raise OrderError(f"Order #{order.id} is already '{order.status}' and cannot be edited.")

    if not cart_items:
        raise CartError("Cart is empty.")
    if not isinstance(cart_items, list):
        raise CartError("Cart must be a list of items.")

    # A guest (QR, no login) gets tighter limits than staff; see cart_limits.
    guest = user is None
    max_lines = GUEST_MAX_CART_LINES if guest else MAX_CART_LINES
    if len(cart_items) > max_lines:
        raise CartError(f"A cart can have at most {max_lines} lines.")

    for item in cart_items:
        if not isinstance(item, dict):
            raise CartError("Each cart item must be an object.")

        menu_item = MenuItem.objects.filter(
            id=item.get("id"),
            tenant=t,
            outlet=o
        ).select_related("vat_class").first()

        if not menu_item:
            raise MenuItemError("Menu item not found.")

        if not menu_item.is_available:
            raise MenuItemError(f"'{menu_item.name}' is currently unavailable.")

        try:
            quantity = line_quantity(
                item.get("quantity", 1),
                GUEST_MAX_LINE_QUANTITY if guest else MAX_LINE_QUANTITY,
            )
        except QuantityError as e:
            raise CartError(e.message)

        note = item.get("note") or ""
        if not isinstance(note, str):
            raise CartError("A note must be text.")
        note = note.strip()
        if len(note) > MAX_NOTE_LENGTH:
            raise CartError(f"A note can be at most {MAX_NOTE_LENGTH} characters.")

        modifier_ids = item.get("modifiers") or []
        if not isinstance(modifier_ids, list):
            raise CartError("Modifiers must be a list.")
        if len(modifier_ids) > MAX_MODIFIERS_PER_LINE:
            raise CartError(f"A dish can have at most {MAX_MODIFIERS_PER_LINE} modifiers.")
        if any(isinstance(mod_id, bool) or not str(mod_id).isdigit() for mod_id in modifier_ids):
            raise ModifierError("Modifier not found or access denied.")
        # Each pick an option this dish offers, every required group picked,
        # no group over its limit: one rule for staff and guests
        # (menu/services/dish_options.py).
        try:
            modifiers = checked_picks(menu_item, modifier_ids)
        except PickRefused as refused:
            raise ModifierError(str(refused))

        # -------------------------------------------------
        # INVENTORY CHECK: warn-only by design (see check_inventory_availability's
        # docstring): it always returns True and only logs a warning, matching the
        # soft-drain-to-0 behavior at KOT time. The `raise InventoryError` this used
        # to have here could never fire and was misleading: removed rather than
        # left as dead code implying orders get blocked on low stock, which they don't.
        # -------------------------------------------------
        check_inventory_availability(menu_item, quantity)

        base_price = menu_item.price * Decimal(quantity)

        # Per-item discount is restricted to the same roles bill.html's own
        # discount button is gated to (owner/manager/cashier/captain), and
        # clamped 0-100 -- mirroring the order-level discount_value gate in
        # billing_views.py's create_order (that comment explains why: a QR
        # guest has user=None and must never be able to set this at all,
        # otherwise discount_pct=100 zeroes an item's price for free with no
        # login required). Without this gate that's exactly what happened.
        item_discount_pct = (
            read_discount(item.get("discount_pct"), "A dish discount", minimum=None)
            if user and user.role in ["owner", "manager", "cashier", "captain"]
            else Decimal("0")
        )
        if item_discount_pct < 0:
            item_discount_pct = Decimal("0")
        elif item_discount_pct > 100:
            item_discount_pct = Decimal("100")
        # The same rules as the bill screen's dish discount: a reason, and the
        # outlet's staff limit (orders/services/discount_policy.py). Raises
        # DiscountRefused, an OrderError, which the caller shows as it is.
        discount_reason = None
        if item_discount_pct > 0:
            discount_reason = read_reason(item.get("discount_reason"))
            check_within_limit(user, o, item_discount_pct, what="A dish discount")

        tax = tax_snapshot_for(menu_item, t)   # GST, or VAT for liquor, as sold today
        if tax["tax_kind"] == "vat" and not o.liquor_allowed_at(timezone.now()):
            # Outside the licensed hours (Outlet.liquor_from / liquor_until).
            raise CartError(
                f"'{menu_item.name}' is liquor, and liquor can be ordered only from "
                f"{o.liquor_hours_text()}."
            )

        order_item = OrderItem.objects.create(
            order=order,
            menu_item=menu_item,
            quantity=quantity,
            price=menu_item.price,
            item_discount_pct=item_discount_pct,
            **tax,
            total_price=base_price,
            notes=note,
            is_takeaway=item.get("is_takeaway") is True,
            status="review" if user is None else "pending"
        )

        # -------------------------------------------------
        # LOG EVENT
        # -------------------------------------------------

        log_event(
            order,
            "item_added",
            user,
            {
                "item": menu_item.name,
                "quantity": quantity
            }
        )
        if discount_reason:
            log_event(order, "item_discount_applied", user, {
                "action": "item_discount_applied", "item_id": order_item.id,
                "discount_pct": str(item_discount_pct), "reason": discount_reason, "via": "cart",
            })

        # -------------------------------------------------
        # ADD MODIFIERS
        # -------------------------------------------------

        modifier_total = Decimal("0")
        modifier_names = []

        for modifier in modifiers:
            # checked_picks() read them through the dish, which this order's
            # tenant and outlet own (the MenuItem lookup above): an option of
            # another restaurant's, or of another dish, never gets here.
            OrderItemModifier.objects.create(
                order_item=order_item,
                modifier=modifier,
                name=modifier.name,
                price=modifier.price
            )

            modifier_total += modifier.price
            modifier_names.append(modifier.name)

        # The note is only what was typed: a till that pasted the modifier
        # names into it too (older JavaScript) would print each one twice.
        typed = note_without_modifiers(order_item.notes, modifier_names)
        if typed != order_item.notes:
            order_item.notes = typed
            order_item.save(update_fields=["notes"])

        # Update total price including modifiers
        if modifier_total > 0:
            total = (menu_item.price * quantity) + (modifier_total * quantity)
            order_item.total_price = total
            order_item.save(update_fields=["total_price"])

    # -------------------------------------------------
    # RECALCULATE TOTALS
    # -------------------------------------------------

    order.recalculate_totals()

    return order


# -------------------------------------------------
# UPDATE TABLE STATE
# -------------------------------------------------
def update_table_state(order):

    table = order.table

    if not table:
        return

    # "billing"/"cleaning" are owned by the billing & payment flows
    # (billing_core.py, payment_views.py, razorpay_views.py,
    # discount_views.py): never overwrite them from item-status churn,
    # e.g. a manager voiding an already-served item mid-bill-review must not
    # silently bounce the table back out of "billing".
    if table.state in ("billing", "cleaning"):
        return

    # Lock the Order row so two staff cancelling different items on the same
    # table serialize correctly instead of racing on table.state.
    order = Order.objects.select_for_update().get(id=order.id)

    # Voided items are inert: they must never keep a table looking active.
    # This is the fix for the "table stuck on Ordering after everything gets
    # cancelled" bug: previously order.items.all() included voided items,
    # so a fully-voided order fell through every branch below into the
    # catch-all "ordering" instead of "free".
    items = order.items.exclude(status="voided")

    if not items.exists():
        table.state = "free"

    elif items.filter(status__in=["sent", "preparing"]).exists():
        table.state = "preparing"

    # "review" (QR guest items awaiting staff approval) gets its own branch
    # rather than folding into sent/preparing: nothing is actually cooking
    # yet, so "preparing" would be a misleading label for the kitchen.
    elif items.filter(status__in=["review", "pending"]).exists():
        table.state = "ordering"

    elif items.filter(status="ready").exists():
        table.state = "ready"

    elif items.exclude(status="served").count() == 0:
        table.state = "ready"

    else:
        table.state = "ordering"

    table.save(update_fields=["state"])