"""
The counter PC card on Setup, Printers in a real browser: its line turns
from "Not set up yet" to "Collecting prints now" while the page is open,
the moment a PC's agent collects with the key, and Replace the print key
asks first, then shows the new key and the old one is refused.

Why (28 Nov 2026): the key was on no screen ("ask Rasova"), and an owner
setting up the counter PC had no way to see that it worked.

Skipped when Playwright or its Chromium isn't installed.
Run: python manage.py test setup.tests.test_counter_pc_browser
"""
from django.test import Client

from core.tests.browser import BrowserTestCase
from core.tests.test_tenant_walk import Restaurant
from tenants.models import Outlet

LINE = 'return document.getElementById("pcState").textContent;'


class CounterPcCardTest(BrowserTestCase):
    def setUp(self):
        self.r = Restaurant("Copper", "cpcb-copper")

    def key(self):
        return str(Outlet.objects.get(pk=self.r.outlet.pk).print_agent_key)

    def test_the_line_turns_green_when_the_pc_starts_collecting(self):
        key = self.key()
        out = self.run_page("/setup/printers/", [
            ("before", LINE),
            # The PC's agent asks for jobs with the key, as it does every 2 s.
            ("collecting", f'await fetch("/orders/agent/jobs/", {{ headers: {{ "X-Agent-Key": "{key}" }} }});'
                           ' return await t.until(() => document.getElementById("pcState").textContent === "Collecting prints now"'
                           ' && document.getElementById("pcState").className);'),
            ("command", 'return document.getElementById("pcCommand").textContent;'),
        ], user=self.r.owner)
        self.assertEqual(out["errors"], [], "\n".join(out["errors"]))
        seen = out["results"]
        self.assertTrue(seen["before"].startswith("Not set up yet"), seen["before"])   # the fixture queues a print
        self.assertEqual(seen["collecting"], "pr-state is-ok")
        self.assertIn(f"--key {key} --install", seen["command"])

    def test_replacing_the_key_asks_first_then_the_page_has_the_new_key(self):
        old = self.key()
        out = self.run_page("/setup/printers/", [
            ("asked", 't.click(\'[data-url="/setup/printers/replace-key/"]\');'
                      ' return await t.until(() => { const el = document.querySelector(".swal2-title"); return el && el.textContent; });'),
            ("yes", 't.click(".swal2-confirm");', {"selector": ".pr-msg.success"}),
            ("after", 'return { command: document.getElementById("pcCommand").textContent,'
                      ' said: document.querySelector(".pr-msg.success").textContent };'),
        ], user=self.r.owner)
        self.assertEqual(out["errors"], [], "\n".join(out["errors"]))
        seen = out["results"]
        self.assertEqual(seen["asked"], "Replace the print key?")
        new = self.key()
        self.assertNotEqual(new, old)
        self.assertIn(f"--key {new} --install", seen["after"]["command"])
        self.assertIn("New print key made", seen["after"]["said"])
        self.assertEqual(Client().get("/orders/agent/jobs/", HTTP_X_AGENT_KEY=old).status_code, 403)
