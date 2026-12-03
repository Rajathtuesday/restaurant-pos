"""
The reports' hourly chart draws a bill at the hour the bill says it was paid.

Why (2 Dec 2026, tuesdays.rasova.net): the Revenue Trajectory chart showed
today's two bills at 03:00 and 05:00. They were paid at 08:40 and 11:27,
India time: the chart was 5 hours 30 minutes early. It read the hour in
Tenant.timezone, a field every restaurant has at its default "UTC" (signup
and Setup never set it), while the business day the chart covers, the bill,
Order History and the exports all read time in the server's zone
(settings.TIME_ZONE, Asia/Kolkata). One report, one clock.

Run: python manage.py test reports.tests.test_hourly_chart_clock
"""
import datetime as dt
from decimal import Decimal as D
from zoneinfo import ZoneInfo

from django.test import TestCase
from django.utils import timezone

from accounts.models import User
from orders.models import Order, Payment
from reports.services.sales_reports import daily_sales, hourly_sales
from tenants.models import Outlet, Tenant

IST = ZoneInfo("Asia/Kolkata")
DAY = dt.date(2026, 12, 2)


class TheHourlyChartReadsTheRestaurantsClockTest(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name="Clock Pub")          # timezone left at its default, as at signup
        self.outlet = Outlet.objects.create(tenant=self.tenant, name="Main")
        self.owner = User.objects.create_user(username="clock_owner", password="pw", role="owner",
                                              tenant=self.tenant, outlet=self.outlet)
        self.paid = {}
        for hour, minute, amount in ((8, 40, "494"), (11, 27, "1150"), (23, 10, "1407")):
            order = Order.objects.create(tenant=self.tenant, outlet=self.outlet, created_by=self.owner,
                                         status="closed", source="dine_in", grand_total=D(amount))
            payment = Payment.objects.create(order=order, method="cash", amount=D(amount))
            when = dt.datetime(DAY.year, DAY.month, DAY.day, hour, minute, tzinfo=IST)
            Payment.objects.filter(pk=payment.pk).update(paid_at=when)
            self.paid[amount] = when

    def bars(self):
        return {row["label"]: row["total"] for row in hourly_sales(self.tenant, self.outlet, DAY, DAY) if row["total"]}

    def test_each_bill_is_drawn_at_the_hour_it_was_paid(self):
        self.assertEqual(self.tenant.timezone, "UTC", "the default every restaurant has")
        self.assertEqual(self.bars(), {"08:00": 494.0, "11:00": 1150.0, "23:00": 1407.0})

    def test_the_chart_agrees_with_the_bill_and_the_days_total(self):
        bars = self.bars()
        for amount, when in self.paid.items():
            stored = Payment.objects.get(amount=D(amount)).paid_at
            shown_on_the_bill = timezone.localtime(stored).strftime("%H:00")    # what bills and history print
            self.assertEqual(bars.get(shown_on_the_bill), float(amount), amount)
        self.assertEqual(sum(bars.values()), daily_sales(self.tenant, self.outlet, DAY, DAY)["total_sales"])

    def test_a_restaurant_whose_timezone_field_says_something_else_still_gets_one_clock(self):
        # The field is read nowhere else: the chart must not be the one screen on another clock.
        Tenant.objects.filter(pk=self.tenant.pk).update(timezone="Europe/London")
        self.tenant.refresh_from_db()
        self.assertEqual(self.bars(), {"08:00": 494.0, "11:00": 1150.0, "23:00": 1407.0})
