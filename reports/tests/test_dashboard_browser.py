"""
The reports dashboard draws its charts, in a real browser.

Why: phase 0 of the frontend plan made base.html's scripts ES modules,
which run only once the page is parsed. The dashboard's script read
themeManager (set by static/js/core/app.js) while the page was still
parsing: it threw "themeManager is not defined" and neither chart was
drawn. The page answered 200, so no test saw it; the browser smoke walk
(core/tests/test_browser_smoke_walk.py) found it on 13 November 2026.

Skipped when Playwright or its Chromium isn't installed.
Run: python manage.py test reports.tests.test_dashboard_browser
"""
from core.tests.browser import BrowserTestCase
from core.tests.test_tenant_walk import Restaurant


class ReportsDashboardBrowserTest(BrowserTestCase):

    def setUp(self):
        self.restaurant = Restaurant("Alpha", "reports-alpha")

    def test_the_sales_chart_is_drawn_with_no_error(self):
        out = self.run_page("/reports/dashboard/", [
            ("chart", 'return await t.until(() => Boolean(Chart.getChart("salesChart")));'),
        ], user=self.restaurant.owner)
        self.assertEqual(out["errors"], [], "the browser reported errors:\n" + "\n".join(out["errors"]))
        self.assertTrue(out["results"]["chart"])

    CHART = ("chart", """
        await t.until(() => Boolean(Chart.getChart("salesChart")));
        const chart = Chart.getChart("salesChart");
        const set = chart.data.datasets[0];
        return { type: chart.config.type, smooth: set.cubicInterpolationMode === "monotone", filled: Boolean(set.fill),
                 hours: chart.data.labels };
    """)

    def paid_at(self, *hours):
        """A paid bill at each hour of today's business day."""
        import datetime as dt

        from django.utils import timezone

        from core.utils import get_business_date
        from orders.models import Order, Payment
        day = get_business_date(timezone.now(), self.restaurant.outlet)
        for hour in hours:
            order = Order.objects.create(tenant=self.restaurant.tenant, outlet=self.restaurant.outlet, status="closed")
            payment = Payment.objects.create(order=order, method="cash", amount=450)
            at = timezone.make_aware(dt.datetime.combine(day, dt.time(hour, 20)))
            Payment.objects.filter(pk=payment.pk).update(paid_at=at)

    def test_a_laptop_gets_the_smooth_line(self):
        """The owner likes the smooth gold line on a laptop (5 Dec 2026);
        bars had replaced it everywhere after an outside review (4 Dec)
        found the curve dipping below zero beside a busy hour. Monotone
        smoothing keeps the look and never swings past its points."""
        self.paid_at(9, 13, 21)
        for width in (1400, 1024):
            out = self.run_page("/reports/dashboard/", [self.CHART], user=self.restaurant.owner,
                                viewport={"width": width, "height": 900})
            self.assertEqual(out["errors"], [], "the browser reported errors:\n" + "\n".join(out["errors"]))
            chart = out["results"]["chart"]
            self.assertEqual((chart["type"], chart["smooth"], chart["filled"], len(chart["hours"])), ("line", True, True, 24), width)

    def test_a_phone_gets_bars_of_the_hours_it_traded(self):
        """24 bars do not fit a phone: it shows the hours from the first
        takings to the last, as bars, each one hour's takings."""
        self.paid_at(9, 13, 21)
        out = self.run_page("/reports/dashboard/", [self.CHART], user=self.restaurant.owner,
                            viewport={"width": 390, "height": 844, "mobile": True})
        self.assertEqual(out["errors"], [], "the browser reported errors:\n" + "\n".join(out["errors"]))
        chart = out["results"]["chart"]
        self.assertEqual(chart["type"], "bar")
        self.assertEqual(chart["hours"], [f"{h:02d}:00" for h in range(9, 22)])
