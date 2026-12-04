"""Customer-facing views: QR menu, digital self-order menu, waiter call."""
import logging
from django.http import JsonResponse, Http404, HttpResponse
from django.shortcuts import render, get_object_or_404
from django.views.decorators.http import require_POST
from django_ratelimit.decorators import ratelimit

from core.ratelimit_keys import guest_by_table_token, guest_by_url_token

from core.features import has_feature
from menu.models import MenuCategory
from menu.services.dish_options import offered_groups
from orders.models import Table
from waiter.models import WaiterCall
from offers.services import page_offers


def qr_menu_page_data(request, outlet, table, qr_token):
    """What static/js/qr_menu/index.js needs, rendered once by
    digital_menu.html as {{ page_data|json_script:"page-data" }}: where it
    sends and asks, the outlet's tax rules for the cart's total (the same
    ones the bill uses), and the token this page was reached with (a
    table's, or the outlet's counter token: never table.qr_token alone, or a
    counter order would have nothing to identify itself with)."""
    from django.middleware.csrf import get_token
    from django.urls import reverse
    return {
        "urls": {
            "create_order": reverse("create-order"),
            # The status page's address with TOKEN where the signed token goes.
            "order_status": reverse("order_status", args=["TOKEN"]),
            "call_waiter": reverse("call_waiter", args=[table.qr_token]) if table else "",
        },
        # Also sets the CSRF cookie: a guest has no session.
        "csrf": get_token(request),
        "table_id": table.id if table else "",
        "table_token": qr_token,
        "poll_ms": 6000,
        "outlet": {
            "inclusive": bool(outlet.gst_inclusive),
            "vatInclusive": bool(outlet.vat_inclusive),
            "composition": bool(outlet.is_composition_scheme),
            "gstRegistered": bool(outlet.is_gst_registered),
        },
    }


def _has_dishes(categories):
    """Whether the menu has a dish a guest can order: without one the page
    says the menu is being set up, instead of "the end of the menu"."""
    return any(item.is_available for category in categories for item in category.items.all())


def qr_menu_structured_data(request, tenant, outlet):
    """The schema.org Restaurant for search engines and link previews, as
    safe JSON text: < > & are escaped, so a name cannot end the script tag."""
    import json
    from django.utils.safestring import mark_safe
    here = request.build_absolute_uri()
    logo = (f"{request.scheme}://{request.get_host()}{tenant.logo.url}" if tenant.logo else "")
    data = {
        "@context": "https://schema.org", "@type": "Restaurant", "name": tenant.name, "image": logo,
        "@id": here, "url": here, "telephone": getattr(outlet, "phone", "") or "",
        "address": {"@type": "PostalAddress", "streetAddress": getattr(outlet, "address", "") or "",
                    "addressLocality": getattr(outlet, "city", "") or "", "addressCountry": "IN"},
        "menu": here, "servesCuisine": "Multi-cuisine", "priceRange": "₹₹",
    }
    text = json.dumps(data, ensure_ascii=False)
    for raw, safe in (("<", "\\u003C"), (">", "\\u003E"), ("&", "\\u0026")):
        text = text.replace(raw, safe)
    return mark_safe(text)

logger = logging.getLogger("pos.menu")


def _dish_tax(categories, tenant):
    """Each dish's tax as the bill will charge it (GST, or VAT for liquor),
    for the cart (static/js/cart_tax.js)."""
    from orders.services.tax_service import sale_tax_map
    return sale_tax_map((item for category in categories for item in category.items.all()), tenant)


def _build_modifier_data(categories):
    """Return a plain dict: {item_id: [{group}]} for items that have modifier groups.

    Deliberately NOT a JSON string: the template embeds this with json_script,
    which does the JSON encoding itself. Returning an already-encoded string
    made it encode twice, so the page's JSON.parse() got a string instead of
    an object and ADD threw for any dish whose id was below the string's length.
    """
    data = {}
    feature_on = None
    for cat in categories:
        for item in cat.items.all():
            if feature_on is None:
                feature_on = has_feature(item.tenant, "modifiers")
            # The one rule the order service keeps too
            # (menu/services/dish_options.py): a switched-off group is not
            # shown (it used to be), nor one with nothing to pick.
            groups = [{
                "id": mg.id, "name": mg.name,
                "is_required": mg.is_required,
                "max_select": mg.max_select,
                "modifiers": [{"id": m.id, "name": m.name, "price": float(m.price)} for m in options],
            } for mg, options in offered_groups(item, feature_on=feature_on)]
            if groups:
                data[str(item.id)] = groups
    return data


# Per guest (IP and token: each table its own allowance on shared Wi-Fi)
# plus a looser cap per IP; see core/ratelimit_keys.py.
@ratelimit(group="menu_view:ip", key="ip", rate="300/m", method="GET", block=False)
@ratelimit(group="menu_view", key=guest_by_url_token, rate="30/m", method="GET", block=False)
def menu_view(request, qr_token):
    """QR-scan entry point. Renders the digital self-order menu.

    qr_token resolves against Table.qr_token first (dine-in, per-table QR).
    If nothing matches, it's checked against Outlet.qr_token -- the
    outlet-wide "Counter / Walk-in" QR for QSR/cafe outlets with no seating
    to hang a per-table QR on. That path renders the same menu with no
    table, so an order placed here lands as table=None (a walk-in order).

    Rate-limited: this is the one public, unauthenticated page every guest
    lands on, doing a real Postgres join + prefetch per hit -- on the
    production box (a single t3.micro with thin memory headroom), an
    unthrottled flood here is the cheapest way to degrade the whole site
    for every tenant. 30/min is 3x a guest's own ~6s order-status polling
    cadence, generous enough for a stray reload or a shared café-WiFi IP.
    """
    if getattr(request, "limited", False):
        return HttpResponse("Too many requests. Please wait a moment.", status=429)

    from core.features import has_feature
    from tenants.models import Outlet

    table = Table.objects.filter(qr_token=qr_token).first()
    if table:
        tenant, outlet = table.tenant, table.outlet
    else:
        outlet = get_object_or_404(Outlet, qr_token=qr_token)
        tenant = outlet.tenant

    if not has_feature(tenant, "qr_menu"):
        raise Http404

    categories = list(
        MenuCategory.objects
        .filter(tenant=tenant, outlet=outlet, is_active=True)
        .prefetch_related("items", "items__modifier_groups__modifier_group__modifiers")
    )
    return render(request, "menu/digital_menu.html", {
        "table":               table,
        "categories":          categories,
        "tenant":              tenant,
        "outlet":              outlet,
        "item_modifier_data":  _build_modifier_data(categories),
        "dish_tax":            _dish_tax(categories, tenant),
        "page_offers":         page_offers(tenant, outlet),
        # The token this page was reached with -- a Table's if one matched,
        # otherwise the Outlet's counter token. The page sends it straight
        # back as table_token; it must never fall back to table.qr_token
        # alone, or a tableless counter order has nothing to identify itself
        # with.
        "qr_token":            str(table.qr_token) if table else str(outlet.qr_token),
        "page_data":           qr_menu_page_data(request, outlet, table,
                                                 str(table.qr_token) if table else str(outlet.qr_token)),
        "structured_data":     qr_menu_structured_data(request, tenant, outlet),
        "has_dishes":          _has_dishes(categories),
    })


# Per guest (IP and token: each table its own allowance on shared Wi-Fi)
# plus a looser cap per IP; see core/ratelimit_keys.py.
@ratelimit(group="call_waiter:ip", key="ip", rate="60/m", method="POST", block=False)
@ratelimit(group="call_waiter", key=guest_by_url_token, rate="10/m", method="POST", block=False)
@require_POST
def call_waiter(request, qr_token):
    """Customer taps 'Call Waiter' from the QR menu.

    Two independent checks, not one: the 60s-per-table debounce below stops
    the same table pinging staff repeatedly, but does nothing to stop many
    different tables being hit, or a flood from one IP -- the per-IP
    @ratelimit above (60 a minute, roomy enough for a whole restaurant on
    one Wi-Fi) is the general guard, checked first.
    """
    if getattr(request, "limited", False):
        return JsonResponse({"error": "Too many requests. Please wait a moment."}, status=429)

    from django.utils import timezone
    from datetime import timedelta
    from core.features import has_feature

    table = get_object_or_404(Table, qr_token=qr_token)
    if not has_feature(table.tenant, "waiter_call"):
        return JsonResponse({"error": "Waiter call is not available."}, status=403)

    recent = WaiterCall.objects.filter(
        table=table, is_resolved=False,
        created_at__gte=timezone.now() - timedelta(seconds=60)
    ).exists()
    if recent:
        return JsonResponse({"error": "A waiter has already been called. Please wait."}, status=429)

    WaiterCall.objects.create(tenant=table.tenant, outlet=table.outlet, table=table)
    return JsonResponse({"success": True})


# Per guest (IP and token: each table its own allowance on shared Wi-Fi)
# plus a looser cap per IP; see core/ratelimit_keys.py.
@ratelimit(group="order_status:ip", key="ip", rate="300/m", method="GET", block=False)
@ratelimit(group="order_status", key=guest_by_url_token, rate="30/m", method="GET", block=False)
def order_status(request, signed_token):
    """
    Public, read-only status poll for a guest who just placed a QR order.
    No login required: a guest has no account. Deliberately returns only
    non-sensitive fields (item names/quantities/status, a plain-English stage)
    and NOTHING financial (no prices, totals, or payment info).

    Keyed off a signed token (order_id was NOT treated as a secret here
    until this fix -- it's a raw sequential integer shared across every
    tenant on the platform, so a bare order_id let anyone enumerate and
    read any restaurant's live order, not just their own). Same pattern as
    public_bill's signed link, see orders/views/public_views.py.

    Rate-limited: a guest's own phone polls this every ~6s (10/min steady
    state) while an order is active -- 30/min gives 3x headroom for a
    stray reload or a second tab, without meaningfully weakening the limit
    against a real flood.
    """
    if getattr(request, "limited", False):
        return JsonResponse({"error": "Too many requests."}, status=429)

    from django.core.signing import BadSignature, SignatureExpired, TimestampSigner
    from orders.models import Order
    from orders.views.public_views import ORDER_STATUS_MAX_AGE, ORDER_STATUS_SALT

    signer = TimestampSigner(salt=ORDER_STATUS_SALT)
    try:
        order_id = signer.unsign(signed_token, max_age=ORDER_STATUS_MAX_AGE)
    except SignatureExpired:
        return JsonResponse({"error": "This order status link has expired."}, status=410)
    except BadSignature:
        return JsonResponse({"error": "Invalid order status link."}, status=400)

    order = get_object_or_404(Order, id=order_id)

    from orders.services.guest_items import guest_reason

    lines = list(order.items.select_related("menu_item"))
    items = [i for i in lines if i.status != "voided"]
    # A dish staff did not accept is listed apart, so it does not just
    # vanish: "Not accepted: Brownie (Not available)".
    refused = [i for i in lines if i.status == "voided" and i.not_accepted]

    # Collapse per-item statuses into one plain-English stage for the customer.
    # Mirrors the staff-facing priority order in orders/views/table_views.py
    # (needs_approval > ordering > preparing > ready > served) but worded for
    # a guest rather than staff.
    statuses = {i.status for i in items}
    if not items and refused:
        stage, label = "not_accepted", "The restaurant could not accept your order"
    elif not items:
        stage, label = "placed", "Order received"
    elif "review" in statuses:
        stage, label = "waiting_confirmation", "Waiting for the restaurant to confirm your order"
    elif statuses & {"sent", "preparing"}:
        stage, label = "preparing", "Your food is being prepared"
    elif "ready" in statuses:
        stage, label = "ready", "Your food is ready!"
    elif statuses and statuses == {"served"}:
        stage, label = "served", "Enjoy your meal!"
    elif "pending" in statuses:
        stage, label = "confirmed", "Order confirmed: sending to the kitchen"
    else:
        stage, label = "placed", "Order received"

    token = getattr(order, "token", None)

    return JsonResponse({
        "order_id": order.id,
        "table": order.table.name if order.table else "Takeaway",
        # QSR only -- lets the guest's own page show "Your order #12 is
        # ready!" matching the public display board (tokens/views.py::display_board).
        "token_display": token.display_number if token else None,
        "token_ready": bool(token and token.ready_at and not token.collected_at),
        "token_collected": bool(token and token.collected_at),
        # Order-level lifecycle status (open/billing/paid/closed/cancelled):
        # NOT item stage. Lets the guest's page know when to stop polling and
        # stop offering "add more items" (billing_views.create_order already
        # refuses to merge into anything that isn't open/billing server-side;
        # this just lets the frontend match that instead of guessing).
        "order_status": order.status,
        "can_add_more": order.status in ("open", "billing"),
        "stage": stage,
        "label": label,
        "items": [
            {
                "name": i.menu_item.name if i.menu_item else "Item",
                "quantity": i.quantity,
                "status": i.status,
            }
            for i in items
        ],
        "not_accepted": [
            {
                "name": i.menu_item.name if i.menu_item else "Item",
                "quantity": i.quantity,
                "reason": guest_reason(i),
            }
            for i in refused
        ],
    })


# Per guest (IP and token: each table its own allowance on shared Wi-Fi)
# plus a looser cap per IP; see core/ratelimit_keys.py.
@ratelimit(group="digital_menu:ip", key="ip", rate="300/m", method="GET", block=False)
@ratelimit(group="digital_menu", key=guest_by_table_token, rate="30/m", method="GET", block=False)
def digital_menu(request):
    """Customer-facing self-order menu with category tabs and cart.

    Rate-limited: the ?table_token=/staff-preview variant of menu_view,
    same real DB cost per hit, same reasoning for the limit.
    """
    if getattr(request, "limited", False):
        return HttpResponse("Too many requests. Please wait a moment.", status=429)

    from core.features import has_feature

    # Deliberately table_token only. A `?table=<id>` fallback used to exist
    # here, resolving a table by its plain integer id with no auth check:
    # table ids are small sequential integers, so that path let anyone
    # enumerate them and have the page hand back that table's real,
    # secret qr_token, completely bypassing the "must physically scan the
    # QR code" guarantee for the whole tenant. Confirmed dead code before
    # removing it: no template or view anywhere links to
    # /menu/digital-menu/?table=, staff's own "preview menu" link
    # (reports/dashboard.html) uses no query params at all.
    table_token = request.GET.get("table_token")
    table = None
    if table_token:
        table = Table.objects.filter(qr_token=table_token).first()

    if table:
        tenant, outlet = table.tenant, table.outlet
    elif request.user.is_authenticated:
        tenant, outlet = request.user.tenant, request.user.outlet
    else:
        raise Http404("No valid table token provided.")

    if not has_feature(tenant, "qr_menu"):
        raise Http404

    categories = list(
        MenuCategory.objects.filter(tenant=tenant, outlet=outlet, is_active=True)
        .prefetch_related("items", "items__modifier_groups__modifier_group__modifiers")
    )

    return render(request, "menu/digital_menu.html", {
        "categories": categories, "table": table, "tenant": tenant, "outlet": outlet,
        "item_modifier_data": _build_modifier_data(categories),
        "dish_tax": _dish_tax(categories, tenant),
        "page_offers": page_offers(tenant, outlet),
        "qr_token": str(table.qr_token) if table else str(outlet.qr_token),
        "page_data": qr_menu_page_data(request, outlet, table,
                                       str(table.qr_token) if table else str(outlet.qr_token)),
        "structured_data": qr_menu_structured_data(request, tenant, outlet),
        "has_dishes": _has_dishes(categories),
    })
