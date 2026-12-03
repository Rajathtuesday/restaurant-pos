"""
Each table name once in an outlet, ignoring case, on every path that names a
table, and in the database under them.

Why (2 Dec 2026): the public demo held two tables both called "t10", and
"13" beside "Table 13" read as a table linked to itself (an outside review).
No path checked: the floor's Tables sheet (add, rename), Setup's rename and
its "add N tables" (which numbered from the count of tables, so after a
rename it made "Table 3" twice), and onboarding (exact case only).

Run: python manage.py test orders.tests.test_table_names
"""
import json

from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, TestCase, TransactionTestCase

from accounts.models import User
from core.features import get_all_known_features
from orders.models import Table
from orders.services.table_names import check_name, clean_name, name_taken, next_numbered_names
from tenants.models import Outlet, Tenant, TenantFeatureOverride


class _Outlet(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name="Names Pub", tenant_type="fine_dining")
        self.outlet = Outlet.objects.create(tenant=self.tenant, name="Main")
        for feature in get_all_known_features():
            TenantFeatureOverride.objects.create(tenant=self.tenant, feature=feature, enabled=True)
        self.owner = User.objects.create_user(username="names_owner", password="pw", role="owner",
                                              tenant=self.tenant, outlet=self.outlet)
        self.client = Client()
        self.client.force_login(self.owner)

    def table(self, name, **kw):
        return Table.objects.create(tenant=self.tenant, outlet=self.outlet, name=name, **kw)

    def names(self):
        return sorted(Table.objects.filter(outlet=self.outlet, is_active=True).values_list("name", flat=True))


class TheRuleTest(_Outlet):
    def test_a_name_is_kept_clean(self):
        self.assertEqual(clean_name("  t10 "), "t10")
        self.assertEqual(clean_name("Roof   top  2"), "Roof top 2")
        self.assertEqual(self.table("  Window  Seat ").name, "Window Seat")

    def test_taken_ignores_case_and_spaces_but_not_the_table_itself(self):
        t10 = self.table("t10")
        for other in ("t10", "T10", " t10 ", "T10  "):
            with self.subTest(other=other):
                self.assertTrue(name_taken(self.outlet, other))
        self.assertFalse(name_taken(self.outlet, "T10", exclude_id=t10.id))
        self.assertFalse(name_taken(self.outlet, "t1"))
        self.assertEqual(str(self._refusal("T10")), "There is already a table called T10.")

    def _refusal(self, name):
        try:
            check_name(self.outlet, name)
        except Exception as e:  # noqa: BLE001 -- the words are what is checked
            return e
        return None

    def test_another_outlet_and_a_switched_off_table_do_not_count(self):
        other = Outlet.objects.create(tenant=self.tenant, name="Second")
        Table.objects.create(tenant=self.tenant, outlet=other, name="t10")
        self.table("t9", is_active=False)
        self.assertFalse(name_taken(self.outlet, "t10"))
        self.assertFalse(name_taken(self.outlet, "t9"))

    def test_numbered_names_go_on_from_the_highest(self):
        for n in ("Table 1", "Table 3", "Bar"):
            self.table(n)
        self.assertEqual(next_numbered_names(self.outlet, 2), ["Table 4", "Table 5"])


class EveryPathRefusesASecondTest(_Outlet):
    def post_json(self, url, body):
        return self.client.post(url, json.dumps(body), content_type="application/json")

    def test_the_floor_tables_sheet_add(self):
        self.table("t10")
        response = self.post_json("/manage-table/", {"action": "create", "name": " T10 ", "section": "Main Hall"})
        self.assertEqual((response.status_code, response.json()), (409, {"error": "There is already a table called T10."}))
        self.assertEqual(self.names(), ["t10"])
        self.assertEqual(self.post_json("/manage-table/", {"action": "create", "name": "  t11 "}).status_code, 200)
        self.assertEqual(self.names(), ["t10", "t11"])

    def test_the_floor_tables_sheet_rename(self):
        self.table("13")
        other = self.table("Table 13")
        response = self.post_json("/manage-table/", {"action": "edit", "table_id": other.id, "name": "13"})
        self.assertEqual(response.status_code, 409)
        other.refresh_from_db()
        self.assertEqual(other.name, "Table 13")
        # renaming a table to its own name in another case is fine
        self.assertEqual(self.post_json("/manage-table/", {"action": "edit", "table_id": other.id, "name": "TABLE 13"}).status_code, 200)

    def test_setup_rename(self):
        self.table("Window")
        door = self.table("Door")
        response = self.post_json(f"/setup/tables/{door.id}/rename/", {"name": "window"})
        self.assertEqual(response.json(), {"success": False, "error": "There is already a table called window."})
        door.refresh_from_db()
        self.assertEqual(door.name, "Door")

    def test_setup_add_n_tables_after_a_rename(self):
        self.table("Table 1")
        second = self.table("Table 2")
        Table.objects.filter(pk=second.pk).update(name="Table 3")     # renamed earlier
        self.client.post("/setup/tables/", {"table_count": "2"})
        self.assertEqual(self.names(), ["Table 1", "Table 3", "Table 4", "Table 5"])

    def test_onboarding_saved_twice_or_in_another_case(self):
        self.table("Rooftop")
        for _ in range(2):
            self.client.post("/setup/onboard/?step=4", {"table_count": "2", "table_prefix": "T", "custom_table_name": "ROOFTOP"})
        self.assertEqual(self.names(), ["Rooftop", "T1", "T2"])


class TheDatabaseHoldsTheRuleTest(_Outlet):
    def test_a_second_name_in_another_case_is_refused_by_the_database(self):
        self.table("t10")
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.table("T10")

    def test_a_switched_off_table_may_share_a_name(self):
        self.table("t10", is_active=False)
        self.table("t10")
        self.assertEqual(Table.objects.filter(outlet=self.outlet, name="t10").count(), 2)


class TheMigrationRenamesTheSecondTest(TransactionTestCase):

    def setUp(self):
        # Outlets as they are today: only the orders app steps back.
        tenants_now = [n for n in MigrationExecutor(connection).loader.graph.leaf_nodes() if n[0] == "tenants"]
        self.before = [("orders", "0075_packed_dishes_carry_the_parcel_charge")] + tenants_now
        self.after = [("orders", "0076_table_name_once_per_outlet")] + tenants_now

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def test_duplicates_as_the_demo_had_them(self):
        executor = MigrationExecutor(connection)
        executor.migrate(self.before)
        old = executor.loader.project_state(self.before).apps
        Tenant_, Outlet_, Table_ = (old.get_model(*m) for m in (("tenants", "Tenant"), ("tenants", "Outlet"), ("orders", "Table")))
        tenant = Tenant_.objects.create(name="Demo Copy", slug="demo-copy-mig")
        outlet = Outlet_.objects.create(tenant=tenant, name="Main")
        other = Outlet_.objects.create(tenant=tenant, name="Second")
        made = [Table_.objects.create(tenant=tenant, outlet=outlet, name=n) for n in ("t10", "t10", "T10 ", "13", " Table  13")]
        elsewhere = Table_.objects.create(tenant=tenant, outlet=other, name="t10")

        executor = MigrationExecutor(connection)
        executor.migrate(self.after)
        Table_ = executor.loader.project_state(self.after).apps.get_model("orders", "Table")
        self.assertEqual([Table_.objects.get(pk=t.pk).name for t in made], ["t10", "t10 (2)", "T10 (3)", "13", "Table 13"])
        self.assertEqual(Table_.objects.get(pk=elsewhere.pk).name, "t10", "another outlet keeps its own t10")
