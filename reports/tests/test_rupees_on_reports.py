"""
Reports write money the one Rasova way: Indian grouping, whole rupees unless
there are paise (core/money.py; static/js/core/money.js on the screens).

Why (2 Dec 2026, an outside review): the dashboard said Rs 10,144 and
Reports said Rs 10144 for the same day, and no report grouped the Indian way
(1,00,000). Reports' templates wrote "Rs{{ amount|floatformat:0 }}" by hand
instead of the shared rule. Bills and invoices keep their own two-decimal
print on purpose and are not covered here.

Run: python manage.py test reports.tests.test_rupees_on_reports
"""
import re
from decimal import Decimal as D
from pathlib import Path

from django.conf import settings
from django.template import Context, Template
from django.test import Client, SimpleTestCase, TestCase

from accounts.models import User
from core.features import get_all_known_features
from orders.models import Order, Payment
from tenants.models import Outlet, Tenant, TenantFeatureOverride

REPORT_TEMPLATES = Path(settings.BASE_DIR) / "reports" / "templates" / "reports"
BY_HAND = re.compile(r"(₹|&#8377;|&#x20B9;)\s*\{\{[^}]*\|floatformat")


class TheFilterTest(SimpleTestCase):
    def test_it_is_the_one_rule(self):
        render = lambda value: Template("{% load money %}{{ v|rupees }}").render(Context({"v": value}))  # noqa: E731
        self.assertEqual(render(D("100000")), "₹1,00,000")
        self.assertEqual(render(10144), "₹10,144")
        self.assertEqual(render(D("10144.50")), "₹10,144.50")
        self.assertEqual(render(None), "₹0")
        self.assertEqual(render(-50), "-₹50")

    def test_an_average_is_whole_rupees_like_the_dashboards(self):
        render = lambda value: Template('{% load money %}{{ v|rupees:"whole" }}').render(Context({"v": value}))  # noqa: E731
        self.assertEqual(render(1322.142857), "₹1,322")
        self.assertEqual(render(D("1268.5")), "₹1,268")      # Python rounds half to even, as round() does on the dashboard
        self.assertEqual(render(None), "₹0")


class NoReportWritesRupeesByHandTest(SimpleTestCase):
    def test_every_report_template_uses_the_filter(self):
        found = []
        for path in sorted(REPORT_TEMPLATES.glob("*.html")):
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if BY_HAND.search(line):
                    found.append(f"{path.name}:{n}: {line.strip()[:90]}")
        self.assertEqual(found, [], "write money with {{ amount|rupees }} ({% load money %})")


class ThePaymentMethodsCardTest(TestCase):
    """It showed how many methods were used ("3"), which tells an owner
    nothing (an outside review, 2 Dec 2026); now the money by method."""

    def test_the_card_says_how_much_came_in_each_way(self):
        tenant = Tenant.objects.create(name="Split Pub")
        outlet = Outlet.objects.create(tenant=tenant, name="Main")
        for feature in get_all_known_features():
            TenantFeatureOverride.objects.create(tenant=tenant, feature=feature, enabled=True)
        owner = User.objects.create_user(username="split_owner", password="pw", role="owner", tenant=tenant, outlet=outlet)
        for method, amount in (("cash", "600"), ("upi", "400"), ("upi", "1250")):
            order = Order.objects.create(tenant=tenant, outlet=outlet, created_by=owner, status="closed", grand_total=D(amount))
            Payment.objects.create(order=order, method=method, amount=D(amount))
        client = Client()
        client.force_login(owner)
        html = client.get("/reports/dashboard/").content.decode()
        card = html.split("Payment Methods</span>", 1)[1].split("</div>\n    </div>", 1)[0]
        self.assertIn("Cash", card)
        self.assertIn("₹600", card)
        self.assertIn("UPI", card)
        self.assertIn("₹1,650", card)
        self.assertNotIn('metric-value">2<', card)


class TheReportsPageTest(TestCase):
    def test_a_lakh_reads_as_a_lakh_and_the_same_as_the_dashboard(self):
        tenant = Tenant.objects.create(name="Lakh Pub")
        outlet = Outlet.objects.create(tenant=tenant, name="Main")
        for feature in get_all_known_features():
            TenantFeatureOverride.objects.create(tenant=tenant, feature=feature, enabled=True)
        owner = User.objects.create_user(username="lakh_owner", password="pw", role="owner", tenant=tenant, outlet=outlet)
        order = Order.objects.create(tenant=tenant, outlet=outlet, created_by=owner, status="closed",
                                     grand_total=D("100000"))
        Payment.objects.create(order=order, method="cash", amount=D("100000"))
        client = Client()
        client.force_login(owner)
        html = client.get("/reports/dashboard/").content.decode()
        self.assertIn("₹1,00,000", html)
        self.assertNotIn("₹100000", html)
