# orders/services/demo_seed.py
"""
Creates (or resets) the public-facing "Demo Bistro" tenant -- the one a
prospect lands in via the /live-demo/ magic link, not the DEBUG-only
/demo/ tenant-switcher in core/views.py (a completely separate, existing
tool for local development, left untouched).

Idempotent by design: safe to run once by hand to set the tenant up, and
safe to run again on a schedule to wipe out whatever a visitor did and
hand the next one a fresh-looking floor plan. The tenant, outlet, owner and
menu are kept (get_or_create; a visitor in trailer mode cannot edit the
menu, staff or settings: accounts/demo_restrictions.py). Wiped and reseeded
every run: the orders, payments and bill numbers, and the floor itself
(_reset_floor). A visitor can add tables, rename them, join them, leave one
seated and call a waiter; until 2 Dec 2026 all of that survived every reset,
and two outside reviewers judged Rasova on a floor of strangers' leftovers.
"""
import random
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from core.utils import get_business_date
from tenants.models import SAMPLE_GSTIN, Tenant, TenantFeatureOverride
from accounts.models import User
from orders.models import BillSeries, Table, Order, OrderItem, Payment
from menu.models import MenuCategory, MenuItem
from setup.models import PaymentConfig
from inventory.models import InventoryItem

DEMO_TENANT_NAME = "Demo Bistro"
DEMO_TENANT_SLUG = "demo-bistro"
DEMO_OWNER_USERNAME = "demo_owner"
# Bills carry GST only with a GSTIN, and the demo is there to show GST bills.
DEMO_GSTIN = SAMPLE_GSTIN

# Generic, deliberately not a real client's actual menu or branding -- this
# is shown to strangers on the open internet.
_MENU = {
    "Starters": [
        ("Paneer Tikka", "220", True),
        ("Chicken 65", "260", False),
        ("Veg Spring Rolls", "180", True),
        ("Chilli Garlic Mushroom", "210", True),
    ],
    "Mains": [
        ("Butter Chicken", "340", False),
        ("Dal Makhani", "240", True),
        ("Paneer Butter Masala", "280", True),
        ("Mutton Rogan Josh", "420", False),
        ("Veg Biryani", "260", True),
    ],
    "Breads": [
        ("Butter Naan", "60", True),
        ("Garlic Naan", "70", True),
        ("Tandoori Roti", "40", True),
    ],
    "Desserts": [
        ("Gulab Jamun", "110", True),
        ("Rasmalai", "130", True),
    ],
    "Beverages": [
        ("Masala Chai", "50", True),
        ("Fresh Lime Soda", "90", True),
        ("Mango Lassi", "120", True),
    ],
}

_TABLE_NAMES = ["T1", "T2", "T3", "T4", "T5", "T6", "T7", "T8"]

# (name, category, unit, stock, low_stock_threshold, reorder_quantity, cost_price)
# A few items are deliberately seeded BELOW their threshold so the low-stock
# alert on the dashboard has something real to show a visitor, not an
# always-empty list.
_INVENTORY = [
    ("Paneer",                "Dairy",      "kg", Decimal("2.5"), Decimal("5"),  Decimal("10"), Decimal("320")),  # low
    ("Chicken",                "Meat",       "kg", Decimal("18"),  Decimal("8"),  Decimal("15"), Decimal("220")),
    ("Basmati Rice",           "Dry Store",  "kg", Decimal("40"),  Decimal("15"), Decimal("25"), Decimal("90")),
    ("Onions",                 "Veggies",    "kg", Decimal("12"),  Decimal("10"), Decimal("20"), Decimal("35")),
    ("Tomatoes",               "Veggies",    "kg", Decimal("3"),   Decimal("8"),  Decimal("15"), Decimal("40")),   # low
    ("Milk",                   "Dairy",      "l",  Decimal("22"),  Decimal("10"), Decimal("20"), Decimal("60")),
    ("Refined Flour (Maida)",  "Dry Store",  "kg", Decimal("25"),  Decimal("10"), Decimal("20"), Decimal("45")),
    ("Cooking Oil",            "Dry Store",  "l",  Decimal("15"),  Decimal("8"),  Decimal("15"), Decimal("140")),
    ("Sugar",                  "Dry Store",  "kg", Decimal("18"),  Decimal("6"),  Decimal("12"), Decimal("48")),
    ("Garam Masala",           "Spices",     "kg", Decimal("0.6"), Decimal("1"),  Decimal("2"),  Decimal("650")),  # low
]

_HISTORY_DAYS = 14
# Bills an hour, India time. The bistro opens at 6 for chai, when a business
# day starts (core.utils), and takes a bill every hour until 11 at night, so
# a day's chart reads as a day of trade. Lunch and dinner are bigger tables
# (_RUSH), not many more bills: every bill is about 20 queries, and the
# reset makes two weeks of them. It used to trade only at 12, 13, 14, 19,
# 20 and 21, about seven bills a day: four spikes on the chart (5 Dec 2026).
_TRADING_HOURS = {hour: 2 if hour in (13, 20) else 1 for hour in range(6, 23)}
_RUSH = {12, 13, 14, 19, 20, 21}
_OPENS = min(_TRADING_HOURS)
_PAYMENT_METHODS = ["cash", "upi", "card"]


def _ensure_tenant_and_owner():
    tenant, _ = Tenant.objects.get_or_create(
        name=DEMO_TENANT_NAME,
        defaults={"tenant_type": "fine_dining", "slug": DEMO_TENANT_SLUG},
    )
    # slug is set at creation via defaults above; if the tenant already
    # existed without one (e.g. created before this field mattered here),
    # backfill it so subdomain redirects after demo login work correctly.
    if not tenant.slug:
        tenant.slug = DEMO_TENANT_SLUG
        tenant.save(update_fields=["slug"])

    outlet = tenant.outlets.first()
    if outlet is None:
        outlet = tenant.outlets.create(name="Demo Bistro - Main")
    if not outlet.is_gst_registered:
        outlet.gst_no = DEMO_GSTIN
        outlet.save(update_fields=["gst_no"])

    owner, created = User.objects.get_or_create(
        username=DEMO_OWNER_USERNAME,
        defaults={"role": "owner", "tenant": tenant, "outlet": outlet},
    )
    if created:
        # Never reachable via the normal password login form -- this
        # account only ever gets a session via the /live-demo/ magic link,
        # which logs it in directly without a password at all.
        owner.set_unusable_password()
        owner.save(update_fields=["password"])
    elif owner.tenant_id != tenant.id or owner.outlet_id != outlet.id:
        owner.tenant = tenant
        owner.outlet = outlet
        owner.save(update_fields=["tenant", "outlet"])
    # A name, so a busy table's gold circle reads "DO", not the "D" of
    # "demo_owner" that an outside review could not place (2 Dec 2026).
    if (owner.first_name, owner.last_name) != ("Demo", "Owner"):
        owner.first_name, owner.last_name = "Demo", "Owner"
        owner.save(update_fields=["first_name", "last_name"])

    return tenant, outlet, owner


def _ensure_feature_overrides(tenant):
    # ai_menu_import is ON by default for fine_dining -- explicitly off
    # here so a curious visitor can't spend the shared Gemini free-tier
    # quota (20 requests/day total, shared across every real tenant) on a
    # demo account. razorpay_gateway is already off-by-default for every
    # tenant unless explicitly turned on, so no override needed there --
    # this demo tenant simply never gets one.
    TenantFeatureOverride.objects.update_or_create(
        tenant=tenant, feature="ai_menu_import",
        defaults={"enabled": False, "notes": "Public demo tenant -- shared AI quota protection"},
    )


def _ensure_payment_config(tenant, outlet):
    config, _ = PaymentConfig.for_outlet(outlet, tenant)
    config.cash_enabled = True
    config.upi_enabled = True
    config.card_enabled = True
    # Deliberately no upi_id set -- a demo tenant showing a real UPI QR
    # would be showing a payment address to strangers on the open internet
    # for money that was never actually meant to be collected.
    config.upi_id = ""
    config.save(update_fields=["cash_enabled", "upi_enabled", "card_enabled", "upi_id"])


def _reset_floor(tenant, outlet):
    """The floor as the seed made it: T1 to T8 in the Main Hall, each once,
    free, no joins, no waiter calls, no reservations. Everything a visitor
    added goes (orders and reservations let go of a table, joins and calls
    go with it). Run after the orders are cleared, before they are reseeded."""
    from crm.models import Reservation
    from tablemerge.models import TableMerge
    from waiter.models import WaiterCall

    TableMerge.objects.filter(tenant=tenant).delete()
    WaiterCall.objects.filter(tenant=tenant).delete()
    Reservation.objects.filter(tenant=tenant).delete()
    keep = {}
    for table in Table.objects.filter(tenant=tenant).order_by("id"):
        if table.outlet_id == outlet.id and table.name in _TABLE_NAMES and table.name not in keep:
            keep[table.name] = table
        else:
            table.delete()
    tables = []
    for name in _TABLE_NAMES:
        table = keep.get(name) or Table(tenant=tenant, outlet=outlet, name=name)
        table.section, table.state, table.is_active = "Main Hall", "free", True
        table.save()
        tables.append(table)
    return tables


def _ensure_menu(tenant, outlet):
    items_by_name = {}
    for cat_name, items in _MENU.items():
        category, _ = MenuCategory.objects.get_or_create(tenant=tenant, outlet=outlet, name=cat_name)
        for name, price, is_veg in items:
            item, _ = MenuItem.objects.get_or_create(
                tenant=tenant, outlet=outlet, category=category, name=name,
                defaults={"price": Decimal(price), "gst_percentage": Decimal("5"), "is_veg": is_veg},
            )
            items_by_name[name] = item
    return items_by_name


def _ensure_inventory(tenant, outlet):
    """
    Force-resets stock levels to the baseline above on every run, same
    philosophy as orders: whatever a visitor changed (a manual stock edit,
    a wastage entry) shouldn't linger for the next one.
    """
    for name, category, unit, stock, threshold, reorder_qty, cost in _INVENTORY:
        InventoryItem.objects.update_or_create(
            tenant=tenant, outlet=outlet, name=name,
            defaults={
                "category": category,
                "unit": unit,
                "stock": stock,
                "low_stock_threshold": threshold,
                "reorder_quantity": reorder_qty,
                "cost_price": cost,
            },
        )


def _planned_bills(day, hour):
    """The bills of one trading hour of one business day, as (minute, rng):
    the same every time they are asked for, so the reset and a visitor's
    arrival agree on them, and the history keeps its shape on every reset.
    The first bill of the day comes a few minutes after the doors open."""
    rng = random.Random(f"{day.isoformat()} {hour}")
    count = _TRADING_HOURS[hour]
    if hour == _OPENS:
        minutes = [rng.randint(2, 9)] + rng.sample(range(10, 60), count - 1)
    else:
        minutes = rng.sample(range(60), count)
    return [(minute, random.Random(f"{day.isoformat()} {hour}:{minute}")) for minute in sorted(minutes)]


def _make_bill(tenant, outlet, owner, all_items, at, rng):
    """One paid bill, dated `at`. daily_sales() reads Payment.paid_at and
    the order lists read Order.created_at; both are auto_now_add, so they
    are moved to `at` after the INSERT."""
    order = Order.objects.create(
        tenant=tenant, outlet=outlet, created_by=owner, status="closed",
        source=rng.choice(["dine_in", "dine_in", "dine_in", "takeaway"]),
    )
    rush = timezone.localtime(at).hour in _RUSH
    for menu_item in rng.sample(all_items, k=rng.randint(3, 5) if rush else rng.randint(1, 2)):
        qty = rng.randint(1, 3) if rush else rng.randint(1, 2)
        OrderItem.objects.create(
            order=order, menu_item=menu_item, quantity=qty,
            price=menu_item.price, gst_percentage=Decimal("5"),
            total_price=menu_item.price * qty, status="served",
        )
    order.recalculate_totals()
    payment = Payment.objects.create(
        order=order, method=rng.choice(_PAYMENT_METHODS),
        amount=order.grand_total, created_by=owner,
    )
    Order.objects.filter(pk=order.pk).update(created_at=at, closed_at=at)
    Payment.objects.filter(pk=payment.pk).update(paid_at=at)


def _trade(tenant, outlet, owner, first_day, until):
    """Make every planned bill from the opening of first_day up to `until`
    that is not on the books yet. A bill's time is its key: planned bills
    fall on the whole minute, a visitor's own bill never does."""
    names = [name for items in _MENU.values() for name, _, _ in items]
    by_name = {m.name: m for m in MenuItem.objects.filter(tenant=tenant, name__in=names)}
    all_items = [by_name[name] for name in names if name in by_name]
    tz = timezone.get_current_timezone()
    opened = timezone.make_aware(datetime.combine(first_day, time(_OPENS)), tz)
    have = set(Payment.objects.filter(order__tenant=tenant, paid_at__gte=opened, paid_at__lte=until)
               .values_list("paid_at", flat=True))
    day = first_day
    while day <= get_business_date(until, outlet):
        for hour in _TRADING_HOURS:
            for minute, rng in _planned_bills(day, hour):
                at = timezone.make_aware(datetime.combine(day, time(hour, minute)), tz)
                if at <= until and at not in have:
                    _make_bill(tenant, outlet, owner, all_items, at, rng)
        day += timedelta(days=1)


def _seed_order_history(tenant, outlet, owner):
    """
    Two weeks of paid bills up to this moment, so the Dashboard and Reports
    have a real trend. Only bills whose time has come: today's rush that has
    not come yet is not on the books (it was once all paid at the moment of
    the reset, one spike on today's chart, 2 Dec 2026). The hours between
    this reset and a visitor's arrival are made by keep_trading().

    On the restaurant's clock (settings.TIME_ZONE): "lunch at 12" is noon
    in India, not 17:30 (2 Dec 2026).
    """
    today = get_business_date(timezone.now(), outlet)
    _trade(tenant, outlet, owner, today - timedelta(days=_HISTORY_DAYS), timezone.now())


def keep_trading(tenant, now=None):
    """The bills the bistro took since the last reset, made when a visitor
    comes in. The reset runs every 2 hours and made today's bills only up
    to its own hour: a visitor at 9:55, after the 8:00 reset, found today's
    sales at 0 and the reports empty (5 Dec 2026). One visitor at a time,
    so two arriving together cannot make the same bill twice."""
    now = now or timezone.now()
    outlet = tenant.outlets.first()
    owner = User.objects.filter(username=DEMO_OWNER_USERNAME, tenant=tenant).first()
    if outlet is None or owner is None:
        return
    with transaction.atomic():
        Tenant.objects.select_for_update().get(pk=tenant.pk)
        _trade(tenant, outlet, owner, get_business_date(now, outlet) - timedelta(days=1), now)


def _clear_transactional_data(tenant):
    # Cascades to OrderItem/OrderEvent through their own FKs, but NOT to
    # Payment -- Payment.order is on_delete=PROTECT (a real production
    # safeguard against ever losing a financial record via an unrelated
    # cascade), so any order a demo visitor actually paid raised
    # ProtectedError here and silently broke every reset after it,
    # including the scheduled one every 2 hours. Payments must go first.
    Payment.objects.filter(order__tenant=tenant).delete()
    Order.objects.filter(tenant=tenant).delete()
    # With the bills gone, their series start again from 000001.
    BillSeries.objects.for_tenant(tenant).delete()


def _seed_order(tenant, outlet, table, owner, items_by_name, dishes):
    """An open order whose dishes went to the kitchen the way a waiter's do
    (a real kitchen ticket), then moved on to where the demo shows them.
    Dishes made straight in their final status had no ticket: the floor
    said "T1, 1 in kitchen" while the Kitchen screen said "All Caught Up"
    (2 Dec 2026)."""
    from kitchen.services.kot_service import create_kot

    order = Order.objects.create(tenant=tenant, outlet=outlet, table=table, created_by=owner,
                                 status="open", source="dine_in")
    made = []
    for name, quantity, status in dishes:
        dish = items_by_name[name]
        made.append((OrderItem.objects.create(
            order=order, menu_item=dish, quantity=quantity, price=dish.price, gst_percentage=Decimal("5"),
            total_price=dish.price * quantity, status="pending"), status))
    create_kot(owner, order, print_on_create=False)          # pending -> sent, on a ticket
    for item, status in made:
        OrderItem.objects.filter(pk=item.pk).update(status=status)
    order.recalculate_totals()
    return order


def _seed_sample_orders(tenant, outlet, tables, items_by_name, owner):
    # Table 1: an order already open mid-service, so the floor plan never
    # looks like an empty shell the moment someone lands on it, and the
    # Kitchen screen has a ticket being cooked.
    _seed_order(tenant, outlet, tables[0], owner, items_by_name,
                [("Paneer Tikka", 1, "served"), ("Butter Naan", 2, "preparing")])
    # Table 3: a second table, further along, so the demo shows more than
    # one state at a glance.
    _seed_order(tenant, outlet, tables[2], owner, items_by_name,
                [("Butter Chicken", 1, "served"), ("Mango Lassi", 2, "served")])


# An open order older than this looks stuck to a visitor; it is moved to
# FRESH_MINUTES ago when one comes in (freshen_open_orders).
STALE_MINUTES = 30
FRESH_MINUTES = 8


def freshen_open_orders(tenant, now=None):
    """Move each open order older than STALE_MINUTES, and its kitchen
    tickets and dishes, so it looks FRESH_MINUTES old; the times inside an
    order keep their order. The demo is reset every 2 hours and its sample
    orders were made at the reset: a visitor found T1 "preparing" for 91
    minutes, its kitchen ticket red and pulsing (an outside review, 4 Dec
    2026). Closed orders, the reports' history, are not touched."""
    from kitchen.models import KOTBatch

    now = now or timezone.now()
    stale = Order.objects.filter(tenant=tenant, status__in=["open", "billing"],
                                 created_at__lt=now - timedelta(minutes=STALE_MINUTES))
    for order in stale:
        shift = now - timedelta(minutes=FRESH_MINUTES) - order.created_at
        Order.objects.filter(pk=order.pk).update(created_at=F("created_at") + shift)
        KOTBatch.objects.filter(order=order).update(created_at=F("created_at") + shift)
        OrderItem.objects.filter(order=order, added_at__isnull=False).update(added_at=F("added_at") + shift)


def create_or_reset_demo_tenant():
    """
    Safe to call any number of times: sets the demo tenant up if it doesn't
    exist yet, and always wipes + reseeds the transactional (order) data so
    a visitor never inherits a mess left by an earlier one.

    Returns the Tenant, for callers that want it (e.g. a management command
    printing a confirmation).
    """
    # One transaction: a visitor during a reset sees the old demo or the new
    # one, never a floor with half its bills.
    with transaction.atomic():
        tenant, outlet, owner = _ensure_tenant_and_owner()
        _ensure_feature_overrides(tenant)
        _ensure_payment_config(tenant, outlet)
        items_by_name = _ensure_menu(tenant, outlet)
        _ensure_inventory(tenant, outlet)

        _clear_transactional_data(tenant)
        tables = _reset_floor(tenant, outlet)
        _seed_sample_orders(tenant, outlet, tables, items_by_name, owner)
        _seed_order_history(tenant, outlet, owner)

    return tenant
