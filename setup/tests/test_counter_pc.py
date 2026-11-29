"""
Setup, Printers, The counter PC: what a restaurant needs to get its bills
printed without asking Rasova (28 Nov 2026, the "setup under 30 minutes"
deal blocker).

The print key, which the print agent proves the restaurant with, was on
no screen: the docs said "ask Rasova", and the agent's Windows sign-in
start never collected the print queue anyway. Now the card has:
  * the setup file for this restaurant (the Windows installer with its
    address and key filled in), and the same line to run by hand;
  * a line that says when the PC's agent last collected;
  * Replace the print key, for a key shared by mistake or a PC that is gone.

Run: python manage.py test setup.tests.test_counter_pc
"""
import json
from unittest import mock

from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from core import offline_copy
from core.tests.test_tenant_walk import Restaurant
from printing.services.status import record_agent_seen
from setup.views import printer_views
from tenants.models import Outlet

PC_SETUP = "/setup/printers/pc-setup/"
REPLACE = "/setup/printers/replace-key/"


class _CounterPc(TestCase):
    def setUp(self):
        cache.clear()
        self.r = Restaurant("Copper", "cpc-copper")
        self.other = Restaurant("Brass", "cpc-brass")

    def as_(self, user):
        c = Client()
        c.force_login(user)
        return c

    def key(self, restaurant=None):
        return str(Outlet.objects.get(pk=(restaurant or self.r).outlet.pk).print_agent_key)

    def page(self, user=None):
        response = self.as_(user or self.r.owner).get("/setup/printers/")
        self.assertEqual(response.status_code, 200)
        return response.content.decode()


class TheCardTest(_CounterPc):
    def test_the_card_offers_this_restaurants_setup_file_and_line(self):
        page = self.page()
        self.assertIn('id="counter-pc"', page)
        self.assertIn(f'href="{PC_SETUP}" download>Download the setup for Copper Outlet</a>', page)
        self.assertIn(f"python rasova_agent.py --server http://testserver --key {self.key()} --install", page)
        self.assertIn('data-action="pc.copy"', page)
        self.assertNotIn(self.key(self.other), page, "never another restaurant's key")

    @override_settings(ALLOWED_HOSTS=[".rasova.net", "testserver"])
    def test_the_line_is_the_address_the_restaurant_uses(self):
        page = self.as_(self.r.owner).get("/setup/printers/", HTTP_HOST="cpc-copper.rasova.net",
                                          **{"wsgi.url_scheme": "https"}).content.decode()
        self.assertIn(f"--server https://cpc-copper.rasova.net --key {self.key()}", page)

    def test_replace_the_key_asks_first_in_rasovas_own_sheet(self):
        page = self.page()
        self.assertIn(f'data-action="post" data-url="{REPLACE}"', page)
        self.assertIn('data-confirm="Replace the print key?"', page)

    def test_the_page_brings_the_pcs_last_visit_for_its_line(self):
        data = self.as_(self.r.owner).get("/setup/printers/").context["page_data"]
        self.assertIsNone(data["pc"]["agent_seen_seconds"], "never collected yet")
        record_agent_seen(self.r.outlet, now=timezone.now() - timezone.timedelta(minutes=5))
        data = self.as_(self.r.owner).get("/setup/printers/").context["page_data"]
        self.assertGreaterEqual(data["pc"]["agent_seen_seconds"], 299)

    def test_a_manager_sees_it_and_a_waiter_has_no_printers_page(self):
        manager = self.r.owner.__class__.objects.create_user(
            username="cpc-manager", password="pw", role="manager", tenant=self.r.tenant, outlet=self.r.outlet)
        self.assertIn('id="counter-pc"', self.page(manager))
        self.assertEqual(self.as_(self.r.staff).get("/setup/printers/").status_code, 403)

    def test_the_demo_shows_no_key_and_no_file(self):
        with mock.patch.object(printer_views, "is_demo_trailer", return_value=True):
            page = self.page()
        card = page[page.index('id="counter-pc"'):page.index("</section>", page.index('id="counter-pc"'))]
        self.assertNotIn(self.key(), card)
        self.assertNotIn(PC_SETUP, card)
        self.assertNotIn(REPLACE, card)

    def test_a_box_has_no_counter_pc_card(self):
        with override_settings(BOX=True, ALLOWED_HOSTS=["*"]):
            from box.models import BoxState
            BoxState.objects.update_or_create(pk=1, defaults={"setup_done_at": timezone.now()})
            response = self.as_(self.r.owner).get("/setup/printers/")
            page = response.content.decode()
            self.assertIsNone(response.context["page_data"]["pc"])
            self.assertEqual(self.as_(self.r.owner).get(PC_SETUP).status_code, 404)
        self.assertNotIn('id="counter-pc"', page)
        self.assertNotIn(self.key(), page)


class TheSetupFileTest(_CounterPc):
    def download(self, user=None, **extra):
        return self.as_(user or self.r.owner).get(PC_SETUP, **extra)

    @override_settings(ALLOWED_HOSTS=[".rasova.net", "testserver"])
    def test_it_is_the_installer_with_this_restaurants_address_and_key(self):
        response = self.download(HTTP_HOST="cpc-copper.rasova.net", **{"wsgi.url_scheme": "https"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Disposition"], 'attachment; filename="rasova_print_setup.bat"')
        text = response.content.decode("utf-8")
        self.assertIn('set "RASOVA_SERVER=https://cpc-copper.rasova.net"\r\n', text)
        self.assertIn(f'set "RASOVA_KEY={self.key()}"\r\n', text)
        self.assertIn('--server "%RASOVA_SERVER%" --key "%RASOVA_KEY%" --install', text)
        self.assertNotIn(self.key(self.other), text)

    def test_every_line_ends_the_windows_way(self):
        body = self.download().content
        self.assertEqual(body.count(b"\n"), body.count(b"\r\n"), "cmd.exe misreads a batch file with bare line feeds")

    def test_it_is_never_kept_by_the_browser_or_the_service_worker(self):
        response = self.download()
        self.assertTrue(response["Cache-Control"].startswith("no-store"), response["Cache-Control"])
        self.assertEqual(response[offline_copy.HEADER], offline_copy.NEVER)

    def test_only_the_owner_or_a_manager_gets_it(self):
        self.assertEqual(self.download(self.r.staff).status_code, 403)
        anonymous = Client().get(PC_SETUP)
        self.assertEqual(anonymous.status_code, 302)
        self.assertNotIn(self.key(), anonymous.content.decode())

    def test_the_demo_does_not_give_it_out(self):
        with mock.patch.object(printer_views, "is_demo_trailer", return_value=True):
            response = self.download()
        self.assertEqual(response.status_code, 302)
        self.assertNotIn(self.key().encode(), response.content)

    def test_the_file_on_rasova_net_stays_blank_for_anyone(self):
        text = Client().get("/agent/rasova_agent_installer.bat").getvalue().decode("utf-8")
        self.assertIn(printer_views.BLANK_SERVER, text)
        self.assertIn(printer_views.BLANK_KEY, text)

    def test_a_template_that_lost_its_blank_lines_fails_loudly(self):
        with mock.patch.object(printer_views.INSTALLER.__class__, "read_bytes", return_value=b"@echo off\r\n"):
            with self.assertRaises(RuntimeError):
                printer_views.personal_installer("https://x.rasova.net", self.key())

    def test_an_odd_host_never_reaches_the_script(self):
        request = mock.Mock(scheme="https", get_host=lambda: 'x.rasova.net" & del *')
        from django.http import Http404
        with self.assertRaises(Http404):
            printer_views.restaurant_address(request)


class ReplaceTheKeyTest(_CounterPc):
    def replace(self, user=None):
        return self.as_(user or self.r.owner).post(REPLACE, data=json.dumps({}), content_type="application/json")

    def poll(self, key):
        return Client().get("/orders/agent/jobs/", HTTP_X_AGENT_KEY=key)

    def test_the_old_key_stops_at_once_and_the_new_one_works(self):
        old = self.key()
        self.assertEqual(self.poll(old).status_code, 200)
        response = self.replace()
        self.assertEqual(response.json(), {"success": True})
        new = self.key()
        self.assertNotEqual(new, old)
        self.assertEqual(self.poll(old).status_code, 403)
        self.assertEqual(self.poll(new).status_code, 200)

    def test_the_old_pcs_last_visit_goes_with_it_and_the_new_pc_shows_at_once(self):
        self.poll(self.key())
        self.assertIsNotNone(Outlet.objects.get(pk=self.r.outlet.pk).print_agent_seen_at)
        self.replace()
        self.assertIsNone(Outlet.objects.get(pk=self.r.outlet.pk).print_agent_seen_at)
        self.poll(self.key())
        self.assertIsNotNone(Outlet.objects.get(pk=self.r.outlet.pk).print_agent_seen_at,
                             "not held back by the old key's once-a-minute marker")

    def test_the_page_then_shows_the_new_key_and_says_what_to_do(self):
        browser = self.as_(self.r.owner)                     # the same browser, so it carries the message
        browser.post(REPLACE, data=json.dumps({}), content_type="application/json")
        page = browser.get("/setup/printers/").content.decode()
        self.assertIn(f"--key {self.key()} --install", page)
        self.assertIn("New print key made", page)

    def test_only_this_restaurant_changes(self):
        theirs = self.key(self.other)
        self.replace()
        self.assertEqual(self.key(self.other), theirs)

    def test_who_may_and_how(self):
        old = self.key()
        self.assertEqual(self.replace(self.r.staff).status_code, 403)
        self.assertEqual(self.as_(self.r.owner).get(REPLACE).status_code, 405)
        self.assertEqual(Client().post(REPLACE).status_code, 302)
        with mock.patch.object(printer_views, "is_demo_trailer", return_value=True):
            self.assertEqual(self.replace().status_code, 403)
        self.assertEqual(self.key(), old)
