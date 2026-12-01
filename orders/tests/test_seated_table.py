"""
A table with people at it and no order: the floor offers what works on it,
and it can be freed, never with a live order on it.

Why (1 Dec 2026, his recording on tuesdays.rasova.net): two tables were
combined and split again while the main table's order was open. The table
that had been joined stays "Ordering" with no order of its own
(tablemerge/services.py unmerge_tables: the party is still seated), and the
floor offered it an order's buttons: "Show Running Order" opened
/order/null/, a 404. After the main table's bill was paid the joined table
stayed taken, with no way to free it short of starting an order and
cancelling it. A seated reservation (crm) leaves a table the same way.

The floor's sheet and card are proven in static/js/tests/tables.test.mjs and
in a real browser in orders/tests/test_tables_browser.py; here, the server:
the floor's data for such a table, freeing it, and the guard that a table
with an open order is never freed by a tap.

Run: python manage.py test orders.tests.test_seated_table
"""
from django.test import TestCase

from accounts.models import User
from core.features import get_all_known_features
from orders.models import Order, Table
from tablemerge.services import merge_tables, unmerge_tables
from tenants.models import Outlet, Tenant, TenantFeatureOverride


class _Floor(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name="Seated Pub", tenant_type="fine_dining")
        self.outlet = Outlet.objects.create(tenant=self.tenant, name="Main")
        for feature in get_all_known_features():
            TenantFeatureOverride.objects.create(tenant=self.tenant, feature=feature, enabled=True)
        self.manager = User.objects.create_user(username="seated_manager", password="pw", role="manager",
                                                tenant=self.tenant, outlet=self.outlet)
        self.t2 = Table.objects.create(tenant=self.tenant, outlet=self.outlet, name="Table 2")
        self.t4 = Table.objects.create(tenant=self.tenant, outlet=self.outlet, name="Table 4", state="ordering")
        self.order = Order.objects.create(tenant=self.tenant, outlet=self.outlet, table=self.t4, status="open",
                                          created_by=self.manager)
        self.client.force_login(self.manager)

    def row(self, table):
        rows = self.client.get("/tables-data/").json()["tables"]
        return next(r for r in rows if r["id"] == table.id)


class ATableLeftSeatedByAnUnmergeTest(_Floor):
    def setUp(self):
        super().setUp()
        unmerge_tables(self.manager, merge_tables(self.manager, self.t4.id, [self.t2.id]).id)
        self.t2.refresh_from_db()

    def test_the_floor_gets_it_as_seated_with_no_order(self):
        self.assertEqual(self.t2.state, "ordering")
        row = self.row(self.t2)
        self.assertEqual((row["status"], row["order_id"]), ("ordering", None))

    def test_it_can_be_freed(self):
        response = self.client.post(f"/clean-table/{self.t2.id}/")
        self.assertEqual(response.status_code, 200)
        self.t2.refresh_from_db()
        self.assertEqual(self.t2.state, "free")
        self.assertEqual(self.row(self.t2)["status"], "free")


class ATableWithAnOpenOrderIsNeverFreedByATapTest(_Floor):
    def test_the_tap_is_refused_and_nothing_changes(self):
        # A floor that was behind: another phone started an order on the
        # table a moment ago. Freeing it would hide a live order.
        for status in ("open", "billing"):
            with self.subTest(status=status):
                Order.objects.filter(pk=self.order.pk).update(status=status)
                response = self.client.post(f"/clean-table/{self.t4.id}/")
                self.assertEqual(response.status_code, 409)
                self.assertIn("Table 4 has an open order", response.json()["error"])
                self.t4.refresh_from_db()
                self.assertEqual(self.t4.state, "ordering")
                self.order.refresh_from_db()
                self.assertEqual(self.order.status, status)

    def test_a_table_whose_order_was_paid_is_cleaned_as_before(self):
        Order.objects.filter(pk=self.order.pk).update(status="paid")
        Table.objects.filter(pk=self.t4.pk).update(state="cleaning")
        self.assertEqual(self.client.post(f"/clean-table/{self.t4.id}/").status_code, 200)
        self.t4.refresh_from_db()
        self.assertEqual(self.t4.state, "free")


class TheNumbersWaitForTheFloorTest(_Floor):
    def test_the_page_does_not_say_zero_tables_before_the_floor_has_loaded(self):
        # His recording: "0 TOTAL TABLES, 0 TABLES FREE" under "Loading
        # Configuration..." on every visit, until the first answer came.
        html = self.client.get("/tables/").content.decode()
        for key in ("total", "free", "active", "billing"):
            with self.subTest(key=key):
                self.assertNotIn(f'id="stat-{key}">0<', html)
                self.assertIn(f'id="stat-{key}">…<', html)
