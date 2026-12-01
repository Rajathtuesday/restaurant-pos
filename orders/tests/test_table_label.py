"""
A table is called what the restaurant named it, once: never "Table Table 2".

Why (1 Dec 2026, his recording on tuesdays.rasova.net): the waiter's screen
said "Table Table 2 / Paneer Tikka is ready". Setup names tables "Table 1",
"Table 2" (setup/views/core_views.py), and five places put their own
"Table " in front of the name: the waiter's kitchen message and service
request cards, the guest's menu on their phone, the printed QR cards, and
the order history's "where". A table named "Window" read "Table Window".

Table.label is the one rule: the name as typed, with "Table " in front
only when the name is a bare number ("7" reads "Table 7").

Run: python manage.py test orders.tests.test_table_label
"""
from django.test import TestCase

from accounts.models import User
from core.features import get_all_known_features
from kitchen.models import KitchenMessage
from orders.models import Order, Table
from tenants.models import Outlet, Tenant, TenantFeatureOverride
from waiter.models import WaiterCall


class TheLabelTest(TestCase):
    def test_a_name_is_kept_and_a_bare_number_gets_table_in_front(self):
        for name, label in (("Table 2", "Table 2"), ("Window", "Window"), ("7", "Table 7"), (" 12 ", "Table 12"),
                            ("T-4", "T-4"), ("table 3", "table 3")):
            with self.subTest(name=name):
                self.assertEqual(Table(name=name).label, label)


class EveryScreenSaysItOnceTest(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name="Label Pub", tenant_type="fine_dining")
        self.outlet = Outlet.objects.create(tenant=self.tenant, name="Main")
        for feature in get_all_known_features():
            TenantFeatureOverride.objects.create(tenant=self.tenant, feature=feature, enabled=True)
        self.owner = User.objects.create_user(username="label_owner", password="pw", role="owner",
                                              tenant=self.tenant, outlet=self.outlet)
        self.tables = {name: Table.objects.create(tenant=self.tenant, outlet=self.outlet, name=name)
                       for name in ("Table 2", "Window", "7")}
        self.client.force_login(self.owner)

    def assertNamedOnce(self, html):
        self.assertNotIn("Table Table", html)
        self.assertNotIn("Table Window", html)

    def test_the_waiters_kitchen_messages_and_service_requests(self):
        for table in self.tables.values():
            order = Order.objects.create(tenant=self.tenant, outlet=self.outlet, table=table, status="open",
                                         created_by=self.owner)
            KitchenMessage.objects.create(tenant=self.tenant, outlet=self.outlet, order=order,
                                          message=f"Paneer Tikka is ready at {table.name}")
            WaiterCall.objects.create(tenant=self.tenant, outlet=self.outlet, table=table)
        html = self.client.get("/waiter-dashboard/").content.decode()
        self.assertNamedOnce(html)
        for label in ("Table 2", "Window", "Table 7"):
            self.assertIn(f'">{label}</div>', html)

    def test_the_guests_menu_on_their_phone(self):
        for table in self.tables.values():
            with self.subTest(table=table.name):
                html = self.client.get(f"/menu/digital-menu/?table_token={table.qr_token}").content.decode()
                self.assertNamedOnce(html)
                self.assertIn(f"&middot; {table.label}</span>", html)

    def test_the_printed_qr_cards(self):
        html = self.client.get("/setup/qr-codes/").content.decode()
        self.assertNamedOnce(html)
        for label in ("Table 2", "Window", "Table 7"):
            self.assertIn(f'<div class="table-name">{label}</div>', html)

    def test_where_an_order_was_in_the_history(self):
        for table in self.tables.values():
            with self.subTest(table=table.name):
                order = Order.objects.create(tenant=self.tenant, outlet=self.outlet, table=table, status="closed",
                                             created_by=self.owner)
                detail = self.client.get(f"/history/{order.id}/detail/").json()
                self.assertEqual(detail["location"], table.label)
