"""
Reports for every branch count the day the restaurant's own way.

A pub's business day can start at 4 AM (the outlet's day start hour, set in
the admin). Reports with no
outlet picked ("All branches", the default for an owner) passed no outlet
to the day helpers, so the day started at 6 AM whatever the restaurant
had set: at 5:30 AM Reports still showed last night with this morning's
4:30 bill in it, while the Dashboard and the Z-report had started the new
day. Found 5 December 2026. With no outlet, the day now starts at the hour
the tenant's outlets share; 6 AM only when nothing is known or the
branches start their days at different hours.

These tests stand at 5:30 AM on 29 September at a pub whose day starts at
4 AM, with bills paid at 10 PM on the 28th, 3 AM and 4:30 AM on the 29th.

Run: python manage.py test reports.tests.test_every_branch_day
"""
import datetime as dt
import zoneinfo
from decimal import Decimal as D
from unittest import mock

from django.test import Client, TestCase

from core.utils import _cutoff_hour, get_business_date
from orders.models import Order, OrderItem, Payment
from reports.services.category_reports import category_sales
from reports.services.comparison_reports import period_comparison
from reports.services.item_reports import top_items
from reports.services.kitchen_reports import kitchen_performance, top_kitchen_items
from reports.services.pl_reports import gross_margin_report
from reports.services.sales_reports import daily_sales, hourly_sales
from reports.services.table_reports import table_turnover
from reports.services.waiter_reports import waiter_performance
from reports.tests.test_reports import create_base_fixtures
from tenants.models import Outlet, Tenant

IST = zoneinfo.ZoneInfo("Asia/Kolkata")
DAY_28, DAY_29 = dt.date(2026, 9, 28), dt.date(2026, 9, 29)
DAWN = dt.datetime(2026, 9, 29, 5, 30, tzinfo=IST)


def at(day, hour, minute=0):
    return dt.datetime(2026, 9, day, hour, minute, tzinfo=IST)


class EveryBranchDayTest(TestCase):

    def setUp(self):
        self.tenant, self.outlet, self.owner, self.paneer = create_base_fixtures()   # Paneer Tikka, Rs 200
        self.outlet.business_day_start_hour = 4
        self.outlet.save(update_fields=["business_day_start_hour"])
        self.sale(at(28, 22), 1)
        self.sale(at(29, 3), 2)        # before 4 AM: still the 28th
        self.sale(at(29, 4, 30), 4)    # after 4 AM: the 29th

    def sale(self, paid, quantity):
        order = Order.objects.create(tenant=self.tenant, outlet=self.outlet, created_by=self.owner,
                                     source="dine_in", status="open")
        OrderItem.objects.create(order=order, menu_item=self.paneer, quantity=quantity, price=D("200"),
                                 gst_percentage=D("5"), total_price=D("200") * quantity, status="served")
        order.recalculate_totals()
        Order.objects.filter(pk=order.pk).update(created_at=paid - dt.timedelta(minutes=30), status="closed")
        payment = Payment.objects.create(order=order, method="cash", amount=order.grand_total)
        Payment.objects.filter(pk=payment.pk).update(paid_at=paid)

    def report(self, **params):
        client = Client()
        client.force_login(self.owner)
        with mock.patch("django.utils.timezone.now", return_value=DAWN):
            response = client.get("/reports/dashboard/", params)
        self.assertEqual(response.status_code, 200)
        return response.context

    def test_all_branches_today_is_the_restaurants_today(self):
        """At 5:30 AM the pub's new day has one bill, the 4:30 one: on
        Reports with no outlet picked, as with the outlet picked."""
        every = self.report()
        one = self.report(outlet=self.outlet.pk)
        self.assertEqual(every["sales"]["orders"], 1)
        self.assertEqual(every["sales"]["total_sales"], one["sales"]["total_sales"])
        self.assertEqual(get_business_date(DAWN, self.outlet), DAY_29)

    def test_all_branches_yesterday_keeps_the_3_am_bill(self):
        """The 3 AM bill was the end of the 28th's night, not the 29th."""
        every = self.report(date_filter="yesterday")
        self.assertEqual(every["sales"]["orders"], 2)
        self.assertEqual(every["sales"]["total_sales"], self.report(date_filter="yesterday", outlet=self.outlet.pk)["sales"]["total_sales"])

    def test_the_hourly_chart_puts_the_bill_at_4_am(self):
        hours = {h["label"]: h["total"] for h in self.report()["hourly_sales"] if h["total"]}
        self.assertEqual(list(hours), ["04:00"])

    def test_every_report_agrees_with_or_without_the_outlet(self):
        """A restaurant with one outlet: "All branches" is that outlet, on
        every report the dashboard and the exports are built from."""
        services = [daily_sales, hourly_sales, top_items, category_sales, table_turnover, waiter_performance,
                    gross_margin_report, period_comparison, kitchen_performance, top_kitchen_items]
        with mock.patch("django.utils.timezone.now", return_value=DAWN):
            for service in services:
                for day in (DAY_28, DAY_29):
                    with self.subTest(service=service.__name__, day=day):
                        every = service(self.tenant, None, day, day)
                        one = service(self.tenant, self.outlet, day, day)
                        self.assertEqual(self.plain(every), self.plain(one))
                with self.subTest(service=service.__name__, day="today"):
                    self.assertEqual(self.plain(service(self.tenant, None)), self.plain(service(self.tenant, self.outlet)))

    @staticmethod
    def plain(result):
        """A report's answer, querysets read out, so two can be compared."""
        if isinstance(result, dict):
            return {k: EveryBranchDayTest.plain(v) for k, v in result.items()}
        if hasattr(result, "model") and hasattr(result, "query"):
            return [EveryBranchDayTest.plain(r) for r in result]
        if isinstance(result, (list, tuple)):
            return [EveryBranchDayTest.plain(r) for r in result]
        return result


class TheDayStartHourTest(TestCase):
    """_cutoff_hour: the one place the hour a day starts is decided."""

    def test_an_outlet_has_its_own_hour(self):
        tenant = Tenant.objects.create(name="One")
        outlet = Outlet.objects.create(tenant=tenant, name="Pub", business_day_start_hour=4)
        self.assertEqual(_cutoff_hour(outlet), 4)
        self.assertEqual(_cutoff_hour(outlet, tenant), 4)

    def test_every_branch_uses_the_hour_they_share(self):
        tenant = Tenant.objects.create(name="Two alike")
        Outlet.objects.create(tenant=tenant, name="North", business_day_start_hour=4)
        Outlet.objects.create(tenant=tenant, name="South", business_day_start_hour=4)
        self.assertEqual(_cutoff_hour(None, tenant), 4)

    def test_branches_that_differ_or_no_tenant_fall_back_to_6_am(self):
        tenant = Tenant.objects.create(name="Two apart")
        Outlet.objects.create(tenant=tenant, name="Pub", business_day_start_hour=4)
        Outlet.objects.create(tenant=tenant, name="Cafe", business_day_start_hour=7)
        self.assertEqual(_cutoff_hour(None, tenant), 6)
        self.assertEqual(_cutoff_hour(None, Tenant.objects.create(name="No outlet yet")), 6)
        self.assertEqual(_cutoff_hour(), 6)
