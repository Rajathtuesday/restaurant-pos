"""
The public demo trades all day, and a visitor sees today's sales whenever
they come in.

Why (5 Dec 2026): at 9:55 in the morning the Demo Bistro's dashboard said
today's sales were 0 and the reports were empty. The 2-hourly reset made
today's bills only in the hours before its own hour (none at the 6:00 and
8:00 resets), nothing made the bills between a reset and a visit, and the
bistro traded only at 12, 13, 14, 19, 20 and 21: yesterday's hourly chart
was four spikes.

Each test sets the clock, so it says the same on any day it runs.

Run: python manage.py test orders.tests.test_demo_trading
"""
import datetime as dt
from collections import Counter
from unittest import mock
from zoneinfo import ZoneInfo

from django.test import Client, TestCase
from django.utils import timezone

from orders.models import Payment
from orders.services.demo_seed import DEMO_TENANT_SLUG, create_or_reset_demo_tenant
from tenants.models import Tenant

IST = ZoneInfo("Asia/Kolkata")
DAY = dt.date(2026, 12, 5)


def clock(hour, minute=0, day=DAY):
    return mock.patch("django.utils.timezone.now",
                      return_value=dt.datetime.combine(day, dt.time(hour, minute), tzinfo=IST))


def visit(*paths):
    """A visitor comes in through the public link and opens each page."""
    client = Client()
    client.get("/live-demo/")
    return [client.get(path) for path in paths]


class TheDemoTradesAllDayTest(TestCase):
    def reset_at(self, hour, minute=0):
        with clock(hour, minute):
            create_or_reset_demo_tenant()
        self.tenant = Tenant.objects.get(slug=DEMO_TENANT_SLUG)

    def bills(self):
        return sorted(timezone.localtime(p.paid_at) for p in
                      Payment.objects.filter(order__tenant=self.tenant, order__table__isnull=True))

    def test_a_visitor_two_hours_after_the_reset_sees_today_selling(self):
        self.reset_at(8)
        with clock(9, 55):
            dashboard, metrics = visit("/reports/dashboard/", "/dashboard/metrics.json")
        hours = {h["label"] for h in dashboard.context["hourly_sales"] if h["total"]}
        self.assertGreater(dashboard.context["sales"]["total_sales"], 0)
        self.assertEqual(hours, {"06:00", "07:00", "08:00", "09:00"})
        self.assertGreater(metrics.json()["today"][0]["orders"], 0)

    def test_the_first_chai_is_on_the_books_minutes_after_opening(self):
        # A business day starts at 6 (core.utils); so does the bistro.
        self.reset_at(6)
        with clock(6, 30):
            dashboard, = visit("/reports/dashboard/")
        self.assertEqual(dashboard.context["start_date"], DAY)
        self.assertGreater(dashboard.context["sales"]["orders"], 0)

    def test_yesterday_took_a_bill_every_hour_it_was_open_and_most_at_lunch_and_dinner(self):
        self.reset_at(15, 20)
        yesterday = Counter()
        for p in Payment.objects.filter(order__tenant=self.tenant, order__table__isnull=True):
            paid = timezone.localtime(p.paid_at)
            if paid.date() == DAY - dt.timedelta(days=1):
                yesterday[paid.hour] += p.amount
        self.assertEqual(set(yesterday), set(range(6, 23)))
        rush = [12, 13, 14, 19, 20, 21]
        quiet = [h for h in range(6, 23) if h not in rush]
        self.assertGreater(min(yesterday[h] for h in (13, 20)), 2 * max(yesterday[h] for h in quiet), yesterday)
        self.assertGreater(sum(yesterday[h] for h in rush) / len(rush), 2 * sum(yesterday[h] for h in quiet) / len(quiet))

    def test_a_visit_makes_the_same_bills_a_reset_would_and_never_one_twice(self):
        self.reset_at(8)
        with clock(11, 40):
            visit()
            visit()
        after_visits = self.bills()
        self.assertEqual(len(after_visits), len(set(after_visits)), "no bill made twice")
        self.reset_at(11, 40)
        self.assertEqual(self.bills(), after_visits)

    def test_no_bill_is_from_the_future(self):
        self.reset_at(13, 5)
        with clock(13, 5):
            visit()
        now = dt.datetime.combine(DAY, dt.time(13, 5), tzinfo=IST)
        self.assertTrue(self.bills())
        self.assertLessEqual(max(self.bills()), now)
