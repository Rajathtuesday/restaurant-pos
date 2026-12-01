"""
Logout, in a real browser with Rasova's own service worker running, lands on
the sign-in page.

Why (1 Dec 2026, spice.rasova.net): pressing Logout showed
{"error": "You're signed out. Sign in again to carry on.", "signed_out": true}
as the page. The service worker passes every page on with its own fetch(),
and the server then sees Sec-Fetch-Dest "empty", the mark of a script, so
SignedOutScriptMiddleware gave the browser the scripts' answer. A test
client cannot show this: only a browser with the worker in charge sends
those headers.

Run: python manage.py test core.tests.test_signed_out_browser
"""
from accounts.models import User
from core.tests.browser import BrowserTestCase
from tenants.models import Outlet, Tenant

WORKER_IN_CHARGE = """
await navigator.serviceWorker.ready;
await t.until(() => navigator.serviceWorker.controller);
return true;
"""
WHERE_WE_LANDED = """
return {
  path: location.pathname,
  type: document.contentType,
  sign_in_form: Boolean(document.querySelector('form input[type="password"]')),
  scripts_answer: document.body.innerText.includes("signed_out"),
};
"""


class LogoutWithTheServiceWorkerTest(BrowserTestCase):

    def setUp(self):
        tenant = Tenant.objects.create(name="Logout Test")
        outlet = Outlet.objects.create(tenant=tenant, name="Main")
        self.owner = User.objects.create_user(username="logout_owner", password="x", role="owner",
                                              tenant=tenant, outlet=outlet)

    def test_logout_shows_the_sign_in_page_not_the_scripts_answer(self):
        out = self.run_page("/shifts/", [
            ("worker", WORKER_IN_CHARGE),
            ("logout", "location.href = '/logout/'; return true;", "/login/"),
            ("landed", WHERE_WE_LANDED),
        ], user=self.owner)
        self.assertEqual(out["errors"], [])
        self.assertEqual(out["results"]["landed"], {
            "path": "/login/", "type": "text/html", "sign_in_form": True, "scripts_answer": False,
        })
