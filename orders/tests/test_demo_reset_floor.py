"""
The public demo's reset puts the floor back, not only the orders.

Why (2 Dec 2026): two outside reviewers judged Rasova on the public demo
(/live-demo/, Demo Bistro). Its floor held tables strangers had added and
renamed over weeks ("13" beside "Table 13", two tables both called "t10",
"t9", "Table 12" to "Table 15"), joins they had made ("13" linked to
"Table 13", read as a table linked to itself) and a table left seated. The
2-hourly reset (orders/services/demo_seed.py) wiped orders and payments only:
its docstring said those were "the only part a demo visitor can mess up".

Run: python manage.py test orders.tests.test_demo_reset_floor
"""
from django.test import Client, TestCase
from django.utils import timezone

from crm.models import Guest, Reservation
from orders.models import Table
from orders.services.demo_seed import _TABLE_NAMES, DEMO_TENANT_SLUG, create_or_reset_demo_tenant
from tablemerge.models import TableMerge
from tenants.models import Tenant
from waiter.models import WaiterCall


class TheResetPutsTheFloorBackTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        # Once for the class (two weeks of bills take seconds); each test
        # starts from it again, rolled back.
        create_or_reset_demo_tenant()
        cls.tenant = Tenant.objects.get(slug=DEMO_TENANT_SLUG)
        cls.outlet = Table.objects.filter(tenant=cls.tenant).first().outlet

    def floor(self):
        """What a visitor sees: each active table's name, section and status."""
        client = Client()
        client.get("/live-demo/")
        rows = client.get("/tables-data/").json()["tables"]
        return sorted((r["name"], r["section"], r["status"]) for r in rows)

    def a_visitors_afternoon(self):
        t = {x.name: x for x in Table.objects.filter(tenant=self.tenant)}
        make = lambda name, section="Main Hall": Table.objects.create(  # noqa: E731
            tenant=self.tenant, outlet=self.outlet, name=name, section=section)
        # (two tables both "t10" can no longer be made: orders/tests/test_table_names.py)
        make("t9"), make("t10"), make("13"), make("Table 13", "Patio")
        Table.objects.filter(pk=t["T5"].pk).update(name="Bar 5", section="Bar")
        merge = TableMerge.objects.create(tenant=self.tenant, outlet=self.outlet, primary_table=t["T2"])
        merge.tables.set([t["T4"]])
        Table.objects.filter(pk=t["T7"].pk).update(state="ordering")         # seated, no order
        Table.objects.filter(pk=t["T8"].pk).update(state="cleaning")
        WaiterCall.objects.create(tenant=self.tenant, outlet=self.outlet, table=t["T6"])
        guest = Guest.objects.create(tenant=self.tenant, name="A Visitor", phone="9000000000")
        Reservation.objects.create(tenant=self.tenant, outlet=self.outlet, guest=guest, table=t["T8"],
                                   reservation_time=timezone.now(), status="seated")

    def test_after_a_reset_the_floor_is_the_fresh_seed_again(self):
        fresh = self.floor()
        self.a_visitors_afternoon()
        self.assertNotEqual(self.floor(), fresh, "the visitor's afternoon shows on the floor")
        create_or_reset_demo_tenant()
        self.assertEqual(self.floor(), fresh)

    def test_one_table_per_seed_name_and_nothing_left_over(self):
        self.a_visitors_afternoon()
        create_or_reset_demo_tenant()
        names = sorted(Table.objects.filter(tenant=self.tenant).values_list("name", flat=True))
        self.assertEqual(names, sorted(_TABLE_NAMES))
        self.assertFalse(TableMerge.objects.filter(tenant=self.tenant).exists())
        self.assertFalse(WaiterCall.objects.filter(tenant=self.tenant).exists())
        self.assertFalse(Reservation.objects.filter(tenant=self.tenant).exists())

    def test_the_kitchen_shows_what_the_floor_says_is_cooking(self):
        # The floor said "T1, 1 in kitchen" while the Kitchen screen said
        # "All Caught Up": the seeded dishes had no kitchen ticket.
        from accounts.models import User
        from orders.services.demo_seed import DEMO_OWNER_USERNAME
        client = Client()
        client.force_login(User.objects.get(username=DEMO_OWNER_USERNAME))
        tickets = client.get("/kitchen-data/").json()["kots"]
        cooking = [(k["table"], i["name"], i["status"]) for k in tickets for i in k["items"]]
        self.assertEqual(cooking, [("T1", "Butter Naan", "preparing")])

    def test_the_banner_names_a_table_the_demo_has(self):
        # It said "Try billing Table 4"; the demo's tables are T1 to T8.
        client = Client()
        client.get("/live-demo/")                       # the public link: trailer mode on
        html = client.get("/tables/").content.decode()
        self.assertIn("Try billing <strong>T4</strong>", html)
        self.assertIn("T4", _TABLE_NAMES)

    def test_the_history_has_lunch_and_dinner_in_india_time(self):
        # The seed set the peak hours on a UTC clock: "lunch at 12" was paid
        # at 17:30 India time and dinner after midnight. The hourly chart read
        # UTC too, which hid it until the chart was fixed (2 Dec 2026).
        from orders.models import Payment
        from orders.services.demo_seed import _TRADING_HOURS
        today = timezone.localdate()
        hours = {timezone.localtime(p.paid_at).hour
                 for p in Payment.objects.filter(order__tenant=self.tenant, order__table__isnull=True)
                 if timezone.localtime(p.paid_at).date() < today}
        self.assertTrue(hours, "the history has paid bills")
        self.assertLessEqual(hours, set(_TRADING_HOURS))

    def test_today_has_no_bill_from_the_future_and_no_pile_at_the_reset(self):
        # Today's bills whose peak hour had not come yet were all paid at the
        # moment of the reset: one spike on today's chart (an outside review).
        import datetime as dt
        from unittest import mock
        from zoneinfo import ZoneInfo
        from orders.models import Payment
        at = dt.datetime.combine(timezone.localdate(), dt.time(15, 20), tzinfo=ZoneInfo("Asia/Kolkata"))
        with mock.patch("django.utils.timezone.now", return_value=at):
            create_or_reset_demo_tenant()
        paid = [timezone.localtime(p.paid_at) for p in
                Payment.objects.filter(order__tenant=self.tenant, order__table__isnull=True)
                if timezone.localtime(p.paid_at).date() == at.date()]
        self.assertTrue(paid, "today has bills")
        self.assertTrue(all(p < at for p in paid), "no bill at or after the reset")
        self.assertGreater(len({p.hour for p in paid}), 1, "spread over the hours already gone")

    def test_the_demo_shows_no_printer_chip(self):
        # The demo never has a print app; a red "Print app not seen for
        # 14415 min" on every screen read as a broken system (an outside
        # review). A real restaurant still gets its facts.
        import datetime as dt
        from accounts.models import User
        from orders.services.demo_seed import DEMO_OWNER_USERNAME
        from tenants.models import Outlet
        Outlet.objects.filter(pk=self.outlet.pk).update(print_agent_seen_at=timezone.now() - dt.timedelta(days=10))
        client = Client()
        client.force_login(User.objects.get(username=DEMO_OWNER_USERNAME))
        self.assertIsNone(client.get("/api/notifications/").json()["printing"])

        other = Tenant.objects.create(name="A Real Pub")
        outlet = Outlet.objects.create(tenant=other, name="Main")
        owner = User.objects.create_user(username="real_pub_owner", password="pw", role="owner", tenant=other, outlet=outlet)
        client.force_login(owner)
        self.assertIsInstance(client.get("/api/notifications/").json()["printing"], dict)

    def test_the_letters_in_the_gold_circle_are_explained_and_mean_someone(self):
        # An outside review: "Unexplained D badge on T1 and T3". It is who
        # took the order; the demo owner had no name, so it was the "d" of
        # "demo_owner", and the legend never said what the circle is.
        client = Client()
        client.get("/live-demo/")
        rows = {r["name"]: r for r in client.get("/tables-data/").json()["tables"]}
        self.assertEqual((rows["T1"]["waiter_initials"], rows["T1"]["waiter_name"]), ("DO", "Demo Owner"))
        self.assertIn("Who took the order", client.get("/tables/").content.decode())

    def test_running_the_reset_twice_changes_nothing(self):
        create_or_reset_demo_tenant()
        first = self.floor()
        create_or_reset_demo_tenant()
        self.assertEqual(self.floor(), first)
