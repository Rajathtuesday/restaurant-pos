"""
Week-over-week and period comparison reports.
Returns current period vs previous period for the same length of time.
"""
from datetime import timedelta

from django.db.models import Sum, Count
from django.utils import timezone

from core.utils import get_business_date, get_business_period
from orders.models import Order


def period_comparison(tenant, outlet=None, start_date=None, end_date=None):
    """
    Compare current period (start_date to end_date) against the previous
    period of equal length.

    Returns a dict with current, previous, and delta (% change) for
    revenue, orders, avg order value, and top-line breakdown.
    """
    if not start_date or not end_date:
        return {}

    span        = (end_date - start_date).days + 1
    prev_end    = start_date - timedelta(days=1)
    prev_start  = prev_end - timedelta(days=span - 1)

    # Business days, as every sales report.
    cur_from, cur_to = get_business_period(start_date, end_date, outlet, tenant=tenant)
    prev_from, prev_to = get_business_period(prev_start, prev_end, outlet, tenant=tenant)
    # A period still running (it ends today) is compared like with like:
    # up to now, against the previous period up to the same point. At 6 pm,
    # today's half day used to be set against all of yesterday, so every
    # afternoon looked like a bad day (2 Dec 2026, an outside review).
    now = timezone.now()
    cut_at = None
    if cur_from <= now < cur_to:
        cur_to = now
        prev_to = min(prev_to, prev_from + (now - cur_from))
        cut_at = timezone.localtime(now)
        # The card names the days really compared: a week seen on Wednesday
        # at 6 pm is set against last Monday to last Wednesday 6 pm, not
        # the whole of last week. (prev_to is the first moment left out.)
        prev_end = max(prev_start, get_business_date(prev_to - timedelta(microseconds=1), outlet, tenant=tenant))

    def _fetch(start, end):
        qs = Order.objects.filter(
            tenant=tenant,
            created_at__gte=start,
            created_at__lt=end,
            status__in=["closed", "paid"],
        )
        if outlet:
            qs = qs.filter(outlet=outlet)

        totals = qs.aggregate(
            revenue   = Sum("grand_total"),
            orders    = Count("id"),
            subtotal  = Sum("subtotal"),
            gst       = Sum("gst_total"),
            discounts = Sum("discount_total"),
        )
        revenue = float(totals["revenue"] or 0)
        orders  = totals["orders"] or 0
        return {
            "revenue":   revenue,
            "orders":    orders,
            "avg_order": round(revenue / orders, 2) if orders else 0,
            "subtotal":  float(totals["subtotal"]  or 0),
            "gst":       float(totals["gst"]       or 0),
            "discounts": float(totals["discounts"] or 0),
        }

    def _delta(curr, prev):
        if prev == 0:
            return None   # can't calculate % change from 0
        return round(((curr - prev) / prev) * 100, 1)

    current  = _fetch(cur_from, cur_to)
    previous = _fetch(prev_from, prev_to)

    return {
        "current":  current,
        "previous": previous,
        "prev_start": prev_start,
        "prev_end":   prev_end,
        "cut_at":     cut_at,      # the clock time both periods stop at, or None for whole periods
        "deltas": {
            "revenue":   _delta(current["revenue"],   previous["revenue"]),
            "orders":    _delta(current["orders"],    previous["orders"]),
            "avg_order": _delta(current["avg_order"], previous["avg_order"]),
            "discounts": _delta(current["discounts"], previous["discounts"]),
        },
    }
