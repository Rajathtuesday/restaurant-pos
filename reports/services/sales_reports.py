# reports/services/sales_reports.py

import logging
from datetime import timedelta

from django.utils import timezone
from django.db.models import Sum
from django.db.models.functions import ExtractHour
from orders.models import Order, Payment
from core.utils import business_date_of, get_business_date, get_business_date_range

logger = logging.getLogger("pos.reports")

def daily_sales(tenant, outlet=None, start_date=None, end_date=None):
    """
    Daily financial report.

    IMPORTANT:
    - Revenue is ALWAYS derived from payments
    - Orders count is based on orders that actually have payments
    """

    if start_date is None: start_date = get_business_date(timezone.now(), outlet, tenant=tenant)
    if end_date is None:   end_date   = get_business_date(timezone.now(), outlet, tenant=tenant)

    logger.debug("Fetching daily_sales for %s | Outlet: %s | %s to %s", tenant, outlet, start_date, end_date)

    # Business-day bounds, not plain calendar dates: a payment at 2 AM on
    # what looks like "the next day" still belongs to the previous business
    # day if it's before the outlet's cutoff hour. Using date__gte/lte
    # against a calendar date would silently drop it from the report.
    range_start, _ = get_business_date_range(start_date, outlet, tenant=tenant)
    _, range_end = get_business_date_range(end_date, outlet, tenant=tenant)

    # ----------------------------
    # PAYMENTS (SOURCE OF TRUTH)
    # ----------------------------
    payments = Payment.objects.filter(
        order__tenant=tenant,
        paid_at__gte=range_start, paid_at__lt=range_end
    )

    if outlet:
        payments = payments.filter(order__outlet=outlet)

    # ----------------------------
    # TOTAL SALES (net of refunds: negative Payment rows from approve_refund cancel out)
    # ----------------------------
    total_sales = payments.aggregate(
        total=Sum("amount")
    )["total"] or 0

    # ----------------------------
    # ORDERS (ONLY THOSE WITH PAYMENTS)
    # ----------------------------
    order_ids = payments.values_list("order_id", flat=True).distinct()

    orders = Order.objects.filter(id__in=order_ids)

    total_orders = orders.count()

    # ----------------------------
    # PAYMENT SPLIT (exclude refund rows: they affect total_sales, not a payment method)
    # ----------------------------
    payment_split = (
        payments
        .exclude(method="refund")
        .values("method")
        .annotate(total=Sum("amount"))
        .order_by("method")
    )

    # Surface refunds as a separate line so the report is transparent
    net_refunds = abs(
        payments.filter(method="refund").aggregate(total=Sum("amount"))["total"] or 0
    )

    # ----------------------------
    # TAX & DISCOUNT TOTALS (FROM ORDERS)
    # ----------------------------
    order_totals = orders.aggregate(
        subtotal=Sum("subtotal"),
        discount=Sum("discount_total"),
        gst=Sum("gst_total"),
        round_off=Sum("round_off")
    )

    # Calculate average order value correctly
    avg_order = float(total_sales) / total_orders if total_orders > 0 else 0

    return {
        "total_sales": float(total_sales),
        "orders": total_orders,
        "avg_order_value": avg_order,
        "payments": list(payment_split),
        "net_refunds": float(net_refunds),
        "subtotal": float(order_totals["subtotal"] or 0),
        "discount": float(order_totals["discount"] or 0),
        "gst_total": float(order_totals["gst"] or 0),
        "round_off": float(order_totals["round_off"] or 0),
    }


def hourly_sales(tenant, outlet=None, start_date=None, end_date=None):
    """
    Shows revenue distribution over time:
    - If 1 day: Groups by Hour (using tenant's local timezone)
    - If multi-day: Groups by Date

    FIX: Uses paid_at (payment date) consistently: same field as daily_sales().
    Previously used order__created_at which caused daily totals and the hourly
    chart to disagree on split-midnight orders.
    """
    if start_date is None: start_date = get_business_date(timezone.now(), outlet, tenant=tenant)
    if end_date is None:   end_date   = get_business_date(timezone.now(), outlet, tenant=tenant)

    # Business-day bounds, same reasoning as daily_sales() above: keeps
    # the two reports agreeing on which payments count as "today".
    range_start, _ = get_business_date_range(start_date, outlet, tenant=tenant)
    _, range_end = get_business_date_range(end_date, outlet, tenant=tenant)

    # Always filter by paid_at: consistent with daily_sales()
    payments = Payment.objects.filter(
        order__tenant=tenant,
        paid_at__gte=range_start,
        paid_at__lt=range_end
    )

    if outlet:
        payments = payments.filter(order__outlet=outlet)

    if start_date != end_date:
        # one bar per business day: a payment at 1 AM is on the day still trading
        payments = payments.annotate(date=business_date_of('paid_at', outlet, tenant=tenant))
        data = payments.values("date").annotate(total=Sum("amount")).order_by("date")

        days_diff = (end_date - start_date).days
        data_dict = {row["date"]: float(row["total"]) for row in data if row["date"]}
        result = []
        for i in range(days_diff + 1):
            curr_date = start_date + timedelta(days=i)
            result.append({
                "label": curr_date.strftime("%b %d"),
                "total": data_dict.get(curr_date, 0)
            })
        return result
    else:
        # One clock for the whole report: the business day above, the bill,
        # Order History and the exports all read time in the server's zone
        # (settings.TIME_ZONE), and ExtractHour with no tzinfo uses that same
        # zone. It used to read Tenant.timezone instead, which every
        # restaurant has at its default "UTC" (nothing sets it), so a bill
        # paid at 11:27 was drawn at 05:00 (2 Dec 2026).
        payments = payments.annotate(hour=ExtractHour("paid_at"))
        data = payments.values("hour").annotate(total=Sum("amount"))

        hours = {h: 0 for h in range(24)}
        for row in data:
            if row["hour"] is not None:
                hours[row["hour"]] = float(row["total"])

        return [{"label": f"{h:02d}:00", "total": hours[h]} for h in range(24)]