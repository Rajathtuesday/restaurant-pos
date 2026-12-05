# reports/services/audit_reports.py
"""
Discount / void staff audit -- who is discounting, comping, and voiding,
how often, and (for voids) why. Built from orders.models.OrderEvent, the
real audit trail, rather than reports.services.table_reports.void_items()
(confirmed dead code: not imported by any view, no staff attribution, and a
signature that doesn't match every sibling report service's
(tenant, outlet=None, start_date=None, end_date=None) convention).

Order-level discounts are unioned across two event shapes: pre- and
post-2026-07-26 (when apply_discount started using its own event_type
instead of the generic "status_changed"). Item-level discounts and
complimentary marks have no old shape to union -- they created no OrderEvent
at all before that same date, so this report is honest that data for those
two categories is only available from then onward, the same way
pl_reports.py is upfront about recipe coverage rather than pretending COGS
is complete.
"""
from decimal import Decimal

from django.db.models import Count, Q, Sum

from core.utils import get_business_date_range
from orders.models import Order, OrderEvent


def discount_void_audit(tenant, outlet=None, start_date=None, end_date=None):
    if not start_date or not end_date:
        return {
            "discounts": [], "item_discounts": [], "comps": [], "voids": [],
            "void_reasons": [], "discount_reasons": [], "comp_reasons": [], "promos_used": [],
            "unpaid_closes": [], "after_bill": [],
        }

    range_start, _ = get_business_date_range(start_date, outlet, tenant=tenant)
    _, range_end = get_business_date_range(end_date, outlet, tenant=tenant)

    base_qs = OrderEvent.objects.filter(
        tenant=tenant, created_at__gte=range_start, created_at__lt=range_end,
    )
    if outlet:
        base_qs = base_qs.filter(outlet=outlet)

    def _by_staff(qs):
        return list(
            qs.values("created_by__username")
            .annotate(count=Count("id"))
            .order_by("-count")
        )

    # Order-level discounts: union the pre- and post-fix event shapes so
    # history isn't lost, but count is the metric (not a summed rupee value
    # -- metadata["value"] can be either a percentage or a flat amount
    # depending on metadata["type"], and the two aren't addable).
    def _not_key(key, values):
        """Events whose metadata[key] is not one of `values`, including events
        that have no such key at all (older events; a plain exclude() would
        drop them, because comparing a missing JSON key gives NULL)."""
        return Q(**{f"metadata__{key}__isnull": True}) | ~Q(**{f"metadata__{key}__in": values})

    # Taking a discount off (value 0) is not a discount given.
    discounts_qs = base_qs.filter(
        Q(event_type="discount_applied")
        | Q(event_type="status_changed", metadata__action="discount_applied")
    ).filter(_not_key("via", ["removed"])).filter(_not_key("value", ["0", "0.00"]))
    discounts = _by_staff(discounts_qs)

    # Item-level discounts and comps -- new event types only, no pre-fix data.
    item_discounts_qs = base_qs.filter(event_type="item_discount_applied").filter(
        _not_key("discount_pct", ["0", "0.00"]))
    item_discounts = _by_staff(item_discounts_qs)
    comps_qs = base_qs.filter(event_type="item_complimentary")
    comps = _by_staff(comps_qs)

    def _by_reason(qs):
        return list(
            qs.exclude(metadata__reason__isnull=True)
            .values("metadata__reason").annotate(count=Count("id")).order_by("-count")
        )

    # Reasons are required from 3 Oct 2026 (orders/services/discount_policy.py);
    # older discounts have none and are simply not in these two lists.
    discount_reasons = _by_reason(discounts_qs.filter(metadata__via__in=["manual", "order_api"])
                                  | item_discounts_qs)
    comp_reasons = _by_reason(comps_qs)
    # Promos, by the bills that used them: paid or closed bills of the
    # period holding a promo, by its name on the bill, with what it took off.
    # (Counting the taps on the bill screen, as this did until 18 Oct 2026,
    # counted promos taken off again and bills later cancelled.)
    promo_bills = Order.objects.filter(
        tenant=tenant, status__in=["paid", "closed"],
        created_at__gte=range_start, created_at__lt=range_end,
    ).exclude(promo_name="")
    if outlet:
        promo_bills = promo_bills.filter(outlet=outlet)
    promos_used = list(
        promo_bills.values("promo_name")
        .annotate(bills=Count("id"), given=Sum("order_discount_total"))
        .order_by("-bills", "promo_name")
    )

    # Voids -- full history (item_voided has always been a dedicated,
    # reliable event type), staff attribution plus a reason breakdown.
    void_qs = base_qs.filter(event_type="item_voided")
    voids = _by_staff(void_qs)
    void_reasons = list(
        void_qs.values("metadata__reason")
        .annotate(count=Count("id"))
        .order_by("-count")
    )

    # Bills closed without payment (a manager or the owner, log_bypass), one
    # row each: they are rare and each one is money. The amount comes from
    # the bill itself, so ones closed before 3 Oct 2026 (no amount or reason
    # recorded) still show what was left unpaid.
    unpaid_closes = []
    for event in (base_qs.filter(event_type="status_changed", metadata__action="payment_gate_bypassed")
                  .select_related("order", "created_by").order_by("created_at")):
        order = event.order
        unpaid = event.metadata.get("unpaid")
        if unpaid is None and order is not None:
            paid = sum((p.amount for p in order.payments.exclude(method="refund")), Decimal("0"))
            unpaid = str(max(order.grand_total - paid, Decimal("0")))
        unpaid_closes.append({
            "when": event.created_at,
            "bill": order.display_number if order is not None else "",
            "unpaid": Decimal(unpaid or "0"),
            "by": event.created_by.username if event.created_by else "Unknown",
            "reason": event.metadata.get("reason") or "",
        })

    # Money taken off a printed bill (orders/services/approvals.py), one row
    # each, with whose PIN approved it. Recorded from 20 Oct 2026; before
    # that a cashier could do these on their own, with nothing recorded.
    after_bill = []
    for event in (base_qs.filter(event_type="changed_after_bill")
                  .select_related("order", "created_by").order_by("created_at")):
        meta = event.metadata or {}
        before = Decimal(meta.get("before") or "0")
        after = Decimal(meta.get("after") or "0")
        after_bill.append({
            "when": event.created_at,
            "bill": event.order.display_number if event.order is not None else "",
            "what": meta.get("what") or "",
            "before": before,
            "after": after,
            "taken_off": before - after,
            "by": event.created_by.username if event.created_by else "Unknown",
            "approved_by": meta.get("approved_by") or "",
            "reason": meta.get("reason") or "",
        })

    return {
        "after_bill": after_bill,
        "unpaid_closes": unpaid_closes,
        "discounts": discounts,
        "item_discounts": item_discounts,
        "comps": comps,
        "voids": voids,
        "void_reasons": void_reasons,
        "discount_reasons": discount_reasons,
        "comp_reasons": comp_reasons,
        "promos_used": promos_used,
    }
