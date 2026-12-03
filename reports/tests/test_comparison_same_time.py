"""
"This period vs previous" compares like with like while the period is
still running: today up to now against yesterday up to the same time.

Why (2 Dec 2026, an outside review): at 6 pm, today's half day was set
against all of yesterday, so every afternoon looked like a bad day.
D5 of md_files/rasova_review_fix_plan_2026-12-02.md.

Run: python manage.py test reports.tests.test_comparison_same_time
"""
import datetime as dt
from decimal import Decimal as D
from unittest import mock
from zoneinfo import ZoneInfo

from django.test import Client, TestCase

from accounts.models import User
from core.features import get_all_known_features
from orders.models import Order
from reports.services.comparison_reports import period_comparison
from tenants.models import Outlet, Tenant, TenantFeatureOverride

IST = ZoneInfo("Asia/Kolkata")
TODAY = dt.date(2026, 12, 2)
SIX_PM = dt.datetime(2026, 12, 2, 18, 0, tzinfo=IST)


class TodayAgainstYesterdayUpToNowTest(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name="Compare Pub")
        self.outlet = Outlet.objects.create(tenant=self.tenant, name="Main")
        for feature in get_all_known_features():
            TenantFeatureOverride.objects.create(tenant=self.tenant, feature=feature, enabled=True)
        self.owner = User.objects.create_user(username="compare_owner", password="pw", role="owner",
                                              tenant=self.tenant, outlet=self.outlet)
        for day, hour, amount in ((1, 12, "500"), (1, 20, "700"), (2, 12, "600")):
            order = Order.objects.create(tenant=self.tenant, outlet=self.outlet, created_by=self.owner,
                                         status="closed", grand_total=D(amount))
            Order.objects.filter(pk=order.pk).update(created_at=dt.datetime(2026, 12, day, hour, 0, tzinfo=IST))

    def compare(self, start, end):
        with mock.patch("django.utils.timezone.now", return_value=SIX_PM):
            return period_comparison(self.tenant, self.outlet, start, end)

    def test_at_6_pm_yesterdays_evening_is_left_out(self):
        today = self.compare(TODAY, TODAY)
        self.assertEqual((today["current"]["revenue"], today["previous"]["revenue"]), (600.0, 500.0))
        self.assertEqual(today["deltas"]["revenue"], 20.0)
        self.assertEqual(today["cut_at"].strftime("%H:%M"), "18:00")

    def test_a_period_that_has_ended_compares_whole_days(self):
        yesterday = self.compare(TODAY - dt.timedelta(days=1), TODAY - dt.timedelta(days=1))
        self.assertEqual(yesterday["current"]["revenue"], 1200.0)
        self.assertIsNone(yesterday["cut_at"])

    def test_a_week_on_wednesday_evening_is_set_against_last_monday_to_wednesday(self):
        # This week, Monday 30 Nov to Sunday 6 Dec, seen on Wednesday 2 Dec at
        # 6 pm: last week up to its Wednesday 6 pm, and the card names those
        # days (it said "23 Nov to 29 Nov" while counting only to the 25th).
        for day, amount in ((24, "300"), (27, "900")):
            order = Order.objects.create(tenant=self.tenant, outlet=self.outlet, created_by=self.owner,
                                         status="closed", grand_total=D(amount))
            Order.objects.filter(pk=order.pk).update(created_at=dt.datetime(2026, 11, day, 12, 0, tzinfo=IST))
        week = self.compare(dt.date(2026, 11, 30), dt.date(2026, 12, 6))
        self.assertEqual((week["current"]["revenue"], week["previous"]["revenue"]), (1800.0, 300.0))
        self.assertEqual((week["prev_start"], week["prev_end"]), (dt.date(2026, 11, 23), dt.date(2026, 11, 25)))

    def test_the_card_says_until_when(self):
        client = Client()
        client.force_login(self.owner)
        with mock.patch("django.utils.timezone.now", return_value=SIX_PM):
            html = client.get("/reports/dashboard/").content.decode()
        self.assertIn("until 18:00", html)
