"""
Print Queue: Complete Test Suite
===================================

HOW THE SYSTEM WORKS
--------------------
Android phones cannot reliably host a WebSocket server (battery optimiser kills it).
Instead, the browser pushes a print job to EC2 via HTTPS, the agent polls EC2 every
2 s over plain HTTP, prints, and marks the job done.

DATA MODEL
----------
  Outlet.print_agent_key : UUID secret that authenticates the agent's HTTP polls.
                             Never exposed to the browser.  One per outlet.
  PrintJob               : One row per receipt.  States: pending → processing → done / failed.
                            Auto-expires after 5 min (stale jobs are not served).

API SURFACE
-----------
  POST /orders/agent/add-job/
      Browser (logged in) queues a job.  Requires order_id in JSON body.
      Server generates ESC/POS lines and stores with printer IP from KitchenStation.
      Returns 422 when no printer is configured for the outlet.

  GET  /orders/agent/jobs/                (key in the X-Agent-Key header)
      Agent polls.  Returns up to 5 pending non-expired jobs.
      Missing or invalid key → 403.  No CSRF needed (auth via key).

  POST /orders/agent/done/<id>/
      Agent marks a job done.  Wrong key or already-done → 404/403.

  POST /orders/agent/failed/<id>/
      Agent records a failure so operators can see it in the DB.

  The key used to be part of these paths (/orders/agent/<key>/jobs/), which
  wrote it into every access log; those paths now 404.

SECURITY
--------
  add-job requires Django session (login_required).
  All agent endpoints authenticate via the outlet's print_agent_key UUID.
  A wrong key always returns 403, even if the job exists.
  The key reaches the agent through the logged-in page (the Android app's
  bridge, or the PC agent's setup command), never in a URL.

Run: python manage.py test orders.tests.test_print_queue --keepdb
"""

import uuid

from django.test import Client, TestCase

from accounts.models import User
from menu.models import MenuCategory, MenuItem
from orders.models import Order, OrderItem
from printing.models import PrintJob
from setup.models import KitchenStation, PaymentConfig
from tenants.models import Outlet, Tenant


# ── Shared fixture ─────────────────────────────────────────────────────────────

class PrintQueueBase(TestCase):
    """Outlet with a configured KitchenStation printer and one menu item."""

    def setUp(self):
        self.tenant = Tenant.objects.create(name="Print Queue Test Tenant")
        self.outlet = Outlet.objects.create(tenant=self.tenant, name="Café Counter")
        PaymentConfig.objects.create(
            tenant=self.tenant, outlet=self.outlet, cash_enabled=True,
        )
        self.owner = User.objects.create_user(
            username="pq_owner", password="testpass",
            tenant=self.tenant, outlet=self.outlet, role="owner",
        )
        self.category = MenuCategory.objects.create(
            tenant=self.tenant, outlet=self.outlet, name="Drinks"
        )
        self.item = MenuItem.objects.create(
            tenant=self.tenant, outlet=self.outlet,
            category=self.category, name="Chai",
            price=20, gst_percentage=0,
        )
        # Default kitchen station with a printer IP
        self.station = KitchenStation.objects.create(
            tenant=self.tenant, outlet=self.outlet,
            name="Cashier", is_default=True, is_active=True,
            printer_ip="192.168.1.100", printer_port=9100,
            printer_encoding="cp437", paper_width_mm=80,
        )
        self.client = Client()
        self.client.login(username="pq_owner", password="testpass")

    def _make_order(self, qty=2, status="open"):
        order = Order.objects.create(
            tenant=self.tenant, outlet=self.outlet,
            created_by=self.owner, source="counter", status=status,
        )
        OrderItem.objects.create(
            order=order, menu_item=self.item,
            quantity=qty, price=self.item.price,
            gst_percentage=self.item.gst_percentage,
            total_price=self.item.price * qty,
        )
        order.recalculate_totals()
        return order

    def _add_job(self, order_id):
        return self.client.post(
            "/orders/agent/add-job/",
            data={"order_id": order_id},
            content_type="application/json",
        )

    def _key(self, key=None):
        return {"X-Agent-Key": key or str(self.outlet.print_agent_key)}

    def _poll(self, key=None):
        return self.client.get("/orders/agent/jobs/", headers=self._key(key))

    def _done(self, job_id, key=None):
        return self.client.post(f"/orders/agent/done/{job_id}/",
                                content_type="application/json", headers=self._key(key))

    def _failed(self, job_id, key=None, error=""):
        return self.client.post(
            f"/orders/agent/failed/{job_id}/", headers=self._key(key),
            data={"error": error},
            content_type="application/json",
        )


# ── add-job: browser-side ─────────────────────────────────────────────────────

class AddJobTests(PrintQueueBase):

    def test_add_job_returns_200_and_job_id(self):
        """Valid order → 200 with job_id."""
        order = self._make_order()
        r = self._add_job(order.id)
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertTrue(d["success"])
        self.assertIn("job_id", d)

    def test_job_created_in_db_with_pending_status(self):
        """Job row is created with status=pending."""
        order = self._make_order()
        r = self._add_job(order.id)
        job_id = r.json()["job_id"]
        job = PrintJob.objects.get(pk=job_id)
        self.assertEqual(job.status, PrintJob.PENDING)
        self.assertEqual(job.outlet, self.outlet)

    def test_job_payload_contains_printer_ip(self):
        """Payload has the station's printer_ip so the agent knows where to print."""
        order = self._make_order()
        r = self._add_job(order.id)
        job = PrintJob.objects.get(pk=r.json()["job_id"])
        self.assertEqual(job.payload["network_host"], "192.168.1.100")
        self.assertEqual(job.payload["network_port"], 9100)

    def test_job_payload_has_escpos_data_b64(self):
        """Payload contains base64-encoded ESC/POS bytes (non-empty, valid base64)."""
        import base64
        order = self._make_order()
        r = self._add_job(order.id)
        job = PrintJob.objects.get(pk=r.json()["job_id"])
        data_b64 = job.payload.get("data_b64", "")
        self.assertGreater(len(data_b64), 0)
        raw = base64.b64decode(data_b64)
        self.assertGreater(len(raw), 0)

    def test_add_job_no_printer_configured_returns_422(self):
        """Outlet with no printer IP → 422 Unprocessable."""
        self.station.printer_ip = ""
        self.station.save()
        order = self._make_order()
        r = self._add_job(order.id)
        self.assertEqual(r.status_code, 422)

    def test_add_job_nonexistent_order_returns_404(self):
        r = self._add_job(999999)
        self.assertEqual(r.status_code, 404)

    def test_add_job_requires_login(self):
        """Unauthenticated request is rejected (redirected to login)."""
        anon = Client()
        order = self._make_order()
        r = anon.post("/orders/agent/add-job/",
                      data={"order_id": order.id},
                      content_type="application/json")
        self.assertNotEqual(r.status_code, 200)

    def test_add_job_invalid_json_returns_400(self):
        r = self.client.post("/orders/agent/add-job/",
                             data="not-json",
                             content_type="application/json")
        self.assertEqual(r.status_code, 400)

    def test_add_job_cross_tenant_order_returns_404(self):
        """Cannot queue a job for another tenant's order."""
        other_tenant = Tenant.objects.create(name="Other Tenant")
        other_outlet = Outlet.objects.create(tenant=other_tenant, name="Other")
        other_owner  = User.objects.create_user(
            username="other_owner", password="x",
            tenant=other_tenant, outlet=other_outlet, role="owner",
        )
        other_order = Order.objects.create(
            tenant=other_tenant, outlet=other_outlet,
            created_by=other_owner, source="counter", status="open",
        )
        r = self._add_job(other_order.id)
        self.assertEqual(r.status_code, 404)

    def test_multiple_jobs_can_be_queued_for_same_order(self):
        """Re-print is allowed: creates a second pending job."""
        order = self._make_order()
        self._add_job(order.id)
        self._add_job(order.id)
        self.assertEqual(PrintJob.objects.filter(outlet=self.outlet).count(), 2)


# ── poll: agent-side ──────────────────────────────────────────────────────────

class PollTests(PrintQueueBase):

    def test_poll_returns_pending_jobs(self):
        """Fresh job appears in poll response."""
        order = self._make_order()
        job_id = self._add_job(order.id).json()["job_id"]
        r = self._poll()
        self.assertEqual(r.status_code, 200)
        ids = [j["id"] for j in r.json()["jobs"]]
        self.assertIn(job_id, ids)

    def test_poll_empty_when_no_jobs(self):
        r = self._poll()
        self.assertEqual(r.json()["jobs"], [])

    def test_poll_invalid_key_returns_403(self):
        r = self._poll(key=str(uuid.uuid4()))
        self.assertEqual(r.status_code, 403)

    def test_poll_malformed_key_returns_403(self):
        r = self._poll(key="not-a-uuid")
        self.assertEqual(r.status_code, 403)

    def test_poll_without_a_key_returns_403(self):
        r = self.client.get("/orders/agent/jobs/")
        self.assertEqual(r.status_code, 403)

    def test_the_key_is_no_longer_accepted_in_the_url(self):
        """It used to be /orders/agent/<key>/jobs/, which logged the secret."""
        key = self.outlet.print_agent_key
        self.assertEqual(self.client.get(f"/orders/agent/{key}/jobs/").status_code, 404)
        self.assertEqual(self.client.post(f"/orders/agent/{key}/done/1/").status_code, 404)
        self.assertEqual(self.client.post(f"/orders/agent/{key}/failed/1/").status_code, 404)

    def test_poll_does_not_return_done_jobs(self):
        """Done jobs must not be served again."""
        order = self._make_order()
        job_id = self._add_job(order.id).json()["job_id"]
        self._poll()
        self._done(job_id)
        ids = [j["id"] for j in self._poll().json()["jobs"]]
        self.assertNotIn(job_id, ids)

    def test_poll_does_not_return_failed_jobs(self):
        order = self._make_order()
        job_id = self._add_job(order.id).json()["job_id"]
        self._poll()
        self._failed(job_id)
        ids = [j["id"] for j in self._poll().json()["jobs"]]
        self.assertNotIn(job_id, ids)

    def test_poll_job_response_has_required_fields(self):
        """Each job in the response has all fields the agent needs."""
        order = self._make_order()
        self._add_job(order.id)
        jobs = self._poll().json()["jobs"]
        self.assertEqual(len(jobs), 1)
        job = jobs[0]
        for field in ("id", "network_host", "network_port", "data_b64"):
            self.assertIn(field, job, f"Missing field: {field}")

    def test_poll_returns_at_most_5_jobs(self):
        """Agent processes in batches of 5 to avoid overload."""
        order = self._make_order()
        for _ in range(8):
            self._add_job(order.id)
        jobs = self._poll().json()["jobs"]
        self.assertLessEqual(len(jobs), 5)

    def test_poll_cross_outlet_key_isolation(self):
        """Agent key from outlet A cannot see outlet B's jobs."""
        other_tenant = Tenant.objects.create(name="Another Cafe")
        other_outlet = Outlet.objects.create(tenant=other_tenant, name="Branch")
        other_owner  = User.objects.create_user(
            username="branch_owner", password="x",
            tenant=other_tenant, outlet=other_outlet, role="owner",
        )
        KitchenStation.objects.create(
            tenant=other_tenant, outlet=other_outlet, name="Cashier",
            is_default=True, is_active=True, printer_ip="192.168.2.5",
        )
        PaymentConfig.objects.create(tenant=other_tenant, outlet=other_outlet, cash_enabled=True)

        # Create a job on the OTHER outlet
        other_client = Client()
        other_client.login(username="branch_owner", password="x")
        other_order = Order.objects.create(
            tenant=other_tenant, outlet=other_outlet,
            created_by=other_owner, source="counter", status="open",
        )
        other_client.post("/orders/agent/add-job/",
                          data={"order_id": other_order.id},
                          content_type="application/json")

        # Poll with OUR outlet's key: should see 0 jobs
        jobs = self._poll().json()["jobs"]
        self.assertEqual(jobs, [])

    def test_stale_jobs_not_returned(self):
        """Jobs older than 5 minutes are expired and not served."""
        from django.utils import timezone
        from datetime import timedelta
        order = self._make_order()
        job_id = self._add_job(order.id).json()["job_id"]
        # Back-date the job
        PrintJob.objects.filter(pk=job_id).update(
            created_at=timezone.now() - timedelta(minutes=6)
        )
        ids = [j["id"] for j in self._poll().json()["jobs"]]
        self.assertNotIn(job_id, ids)

    def test_fresh_jobs_returned_within_ttl(self):
        """Jobs within the 5-min window ARE returned."""
        from django.utils import timezone
        from datetime import timedelta
        order = self._make_order()
        job_id = self._add_job(order.id).json()["job_id"]
        PrintJob.objects.filter(pk=job_id).update(
            created_at=timezone.now() - timedelta(minutes=4)
        )
        ids = [j["id"] for j in self._poll().json()["jobs"]]
        self.assertIn(job_id, ids)


# ── done: agent-side ──────────────────────────────────────────────────────────

class DoneTests(PrintQueueBase):

    def test_done_marks_job_done(self):
        order = self._make_order()
        job_id = self._add_job(order.id).json()["job_id"]
        self._poll()
        r = self._done(job_id)
        self.assertEqual(r.status_code, 200)
        job = PrintJob.objects.get(pk=job_id)
        self.assertEqual(job.status, PrintJob.DONE)
        self.assertIsNotNone(job.done_at)

    def test_done_invalid_key_returns_403(self):
        order = self._make_order()
        job_id = self._add_job(order.id).json()["job_id"]
        r = self._done(job_id, key=str(uuid.uuid4()))
        self.assertEqual(r.status_code, 403)
        # Job should still be pending
        self.assertEqual(PrintJob.objects.get(pk=job_id).status, PrintJob.PENDING)

    def test_done_wrong_outlet_key_cannot_mark_other_outlets_job(self):
        """Outlet B's key cannot mark outlet A's job done: returns 404 (not 403)
        so the response doesn't reveal that the job exists for another outlet."""
        other_outlet = Outlet.objects.create(tenant=self.tenant, name="Branch 2")
        order = self._make_order()
        job_id = self._add_job(order.id).json()["job_id"]
        r = self._done(job_id, key=str(other_outlet.print_agent_key))
        self.assertEqual(r.status_code, 404)

    def test_done_already_done_returns_404(self):
        """Marking a done job done again → 404 (idempotency guard)."""
        order = self._make_order()
        job_id = self._add_job(order.id).json()["job_id"]
        self._poll()
        self._done(job_id)
        r = self._done(job_id)
        self.assertEqual(r.status_code, 404)

    def test_done_nonexistent_job_returns_404(self):
        r = self._done(999999)
        self.assertEqual(r.status_code, 404)


# ── failed: agent-side ────────────────────────────────────────────────────────

class FailedTests(PrintQueueBase):

    def test_failed_marks_job_failed_with_error_message(self):
        order = self._make_order()
        job_id = self._add_job(order.id).json()["job_id"]
        self._poll()
        r = self._failed(job_id, error="Connection refused 192.168.1.100:9100")
        self.assertEqual(r.status_code, 200)
        job = PrintJob.objects.get(pk=job_id)
        self.assertEqual(job.status, PrintJob.FAILED)
        self.assertIn("Connection refused", job.error_msg)

    def test_failed_invalid_key_returns_403(self):
        order = self._make_order()
        job_id = self._add_job(order.id).json()["job_id"]
        r = self._failed(job_id, key=str(uuid.uuid4()))
        self.assertEqual(r.status_code, 403)

    def test_failed_job_not_returned_in_next_poll(self):
        """Failed job does not loop forever in the queue."""
        order = self._make_order()
        job_id = self._add_job(order.id).json()["job_id"]
        self._poll()
        self._failed(job_id)
        ids = [j["id"] for j in self._poll().json()["jobs"]]
        self.assertNotIn(job_id, ids)

    def test_error_message_truncated_to_512_chars(self):
        """Oversized error strings are clamped to protect the DB."""
        order = self._make_order()
        job_id = self._add_job(order.id).json()["job_id"]
        self._poll()
        self._failed(job_id, error="x" * 1000)
        self.assertLessEqual(len(PrintJob.objects.get(pk=job_id).error_msg), 512)


# ── Security: key isolation ───────────────────────────────────────────────────

class KeySecurityTests(PrintQueueBase):

    def test_each_outlet_gets_unique_key(self):
        """Two outlets must never share a key."""
        other = Outlet.objects.create(tenant=self.tenant, name="Other Branch")
        self.assertNotEqual(self.outlet.print_agent_key, other.print_agent_key)

    def test_agent_key_is_uuid(self):
        """Key must be a valid UUID (not guessable short string)."""
        key = self.outlet.print_agent_key
        self.assertIsInstance(key, uuid.UUID)

    def test_poll_requires_exact_key_match(self):
        """Even a one-character-off key is rejected."""
        key_str = str(self.outlet.print_agent_key)
        # Flip last char
        bad_key = key_str[:-1] + ("0" if key_str[-1] != "0" else "1")
        r = self._poll(key=bad_key)
        self.assertEqual(r.status_code, 403)

    def test_pages_hand_the_key_over_without_putting_it_in_a_url(self):
        """The Android app is given the server and the key separately, and
        the PC agent is shown --server/--key; both used to be built into
        /orders/agent/<key>/.

        Since 12 Nov 2026 base.html carries no script: the page hands the
        key over in its rasova-data block and static/js/core does the rest
        (platform.js for the app, pwa.js for the PC agent's command)."""
        import json
        import re
        from pathlib import Path
        from django.conf import settings
        self.client.force_login(self.owner)
        html = self.client.get("/dashboard/").content.decode()
        key = str(self.outlet.print_agent_key)
        data = json.loads(re.search(r'<script id="rasova-data" type="application/json">(.*?)</script>', html, re.S).group(1))
        self.assertEqual(data["agent_key"], key)
        self.assertNotIn(f"/orders/agent/{key}", html)
        self.assertEqual(html.count(key), 1, "the key is on the page once, in the data block")

        core = Path(settings.BASE_DIR) / "static" / "js" / "core"
        self.assertIn("bridge.startPrintingWithKey(serverUrl, agentKey)", (core / "platform.js").read_text(encoding="utf-8"))
        self.assertIn("--server '${serverUrl}' --key '${agentKey}'", (core / "pwa.js").read_text(encoding="utf-8"))
        self.assertIn("agentKey: data.agent_key", (core / "app.js").read_text(encoding="utf-8"))
        # no script puts a key into an agent address
        for script in (Path(settings.BASE_DIR) / "static" / "js").rglob("*.js"):
            self.assertIsNone(re.search(r"/orders/agent/[^\s\"'`]*\$\{", script.read_text(encoding="utf-8", errors="ignore")),
                              f"{script.name} builds an agent address with a value in it")

    def test_only_the_people_who_set_printing_up_are_handed_the_key(self):
        """The key prints to the restaurant's printers from anywhere on the
        internet. Until 30 Nov 2026 every signed-in page carried it, so any
        waiter could read it from the page source. Now a page carries it only
        for the roles that may open Setup, Printers, who see it there anyway
        (the setup command); for anyone else it is not on the page at all."""
        from django.test import RequestFactory
        from core.context_processors import frontend
        key = str(self.outlet.print_agent_key)
        handed = {}
        for role, _label in User.ROLE_CHOICES:
            user = User.objects.create_user(
                username=f"pq_page_{role}", password="testpass",
                tenant=self.tenant, outlet=self.outlet, role=role,
            )
            request = RequestFactory().get("/dashboard/", HTTP_HOST="testserver")
            request.user, request.session = user, {}
            handed[role] = frontend(request)["rasova_page"].get("agent_key")
        self.assertEqual({role for role, given in handed.items() if str(given) == key}, {"owner", "manager"})
        self.assertEqual({role for role, given in handed.items() if given}, {"owner", "manager"})

        # and on a real page a waiter opens, the key appears nowhere
        waiter = User.objects.get(username="pq_page_waiter")
        self.client.force_login(waiter)
        page = self.client.get("/tables/", follow=True)
        self.assertEqual(page.status_code, 200)
        self.assertIn('id="rasova-data"', page.content.decode())
        self.assertNotIn(key, page.content.decode())


# ── Tenant isolation (new tenant_id filter) ───────────────────────────────────

class TenantIsolationTests(PrintQueueBase):
    """
    The poll/done/failed queries filter on BOTH tenant_id AND outlet.
    These tests verify no cross-tenant bleed is possible even with a known job_id.
    """

    def _make_other_tenant_job(self):
        """Set up a second tenant with its own outlet, station, order, and queued job."""
        other_tenant = Tenant.objects.create(name="Rival Corp")
        other_outlet = Outlet.objects.create(tenant=other_tenant, name="Rival Outlet")
        PaymentConfig.objects.create(tenant=other_tenant, outlet=other_outlet, cash_enabled=True)
        other_user = User.objects.create_user(
            username="rival_owner", password="x",
            tenant=other_tenant, outlet=other_outlet, role="owner",
        )
        from setup.models import KitchenStation
        KitchenStation.objects.create(
            tenant=other_tenant, outlet=other_outlet, name="Cashier",
            is_default=True, is_active=True, printer_ip="10.0.0.50",
        )
        cat = MenuCategory.objects.create(
            tenant=other_tenant, outlet=other_outlet, name="Food"
        )
        item = MenuItem.objects.create(
            tenant=other_tenant, outlet=other_outlet, category=cat,
            name="Tea", price=15, gst_percentage=0,
        )
        order = Order.objects.create(
            tenant=other_tenant, outlet=other_outlet,
            created_by=other_user, source="counter", status="open",
        )
        OrderItem.objects.create(
            order=order, menu_item=item, quantity=1, price=15,
            gst_percentage=0, total_price=15,
        )
        order.recalculate_totals()
        rival_client = Client()
        rival_client.login(username="rival_owner", password="x")
        r = rival_client.post(
            "/orders/agent/add-job/",
            data={"order_id": order.id},
            content_type="application/json",
        )
        return other_outlet, r.json()["job_id"]

    def test_poll_cross_tenant_job_invisible(self):
        """Our outlet key sees zero jobs even when another tenant has pending jobs."""
        self._make_other_tenant_job()
        self.assertEqual(self._poll().json()["jobs"], [])

    def test_done_cross_tenant_job_returns_404(self):
        """Our outlet key cannot mark another tenant's job done: 404, job stays pending."""
        _, rival_job_id = self._make_other_tenant_job()
        r = self._done(rival_job_id)
        self.assertEqual(r.status_code, 404)
        self.assertEqual(PrintJob.objects.get(pk=rival_job_id).status, PrintJob.PENDING)

    def test_failed_cross_tenant_job_silently_ignored(self):
        """Our outlet key cannot fail another tenant's job: 200 but job stays pending."""
        _, rival_job_id = self._make_other_tenant_job()
        r = self._failed(rival_job_id, error="attempted cross-tenant failure")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(PrintJob.objects.get(pk=rival_job_id).status, PrintJob.PENDING)

    def test_job_tenant_set_to_creator_tenant(self):
        """PrintJob.tenant_id always equals the requesting user's tenant: no cross-contamination."""
        order = self._make_order()
        job_id = self._add_job(order.id).json()["job_id"]
        self.assertEqual(PrintJob.objects.get(pk=job_id).tenant_id, self.tenant.id)


# ── add-job edge cases ────────────────────────────────────────────────────────

class AddJobEdgeCaseTests(PrintQueueBase):

    def test_empty_body_returns_400(self):
        """Completely empty POST body → JSON parse fails → 400."""
        r = self.client.post(
            "/orders/agent/add-job/", data=b"", content_type="application/json"
        )
        self.assertEqual(r.status_code, 400)

    def test_non_integer_order_id_returns_400(self):
        """String order_id → int() raises ValueError → 400."""
        r = self.client.post(
            "/orders/agent/add-job/",
            data={"order_id": "not-a-number"},
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 400)

    def test_missing_order_id_returns_404(self):
        """No order_id in body defaults to 0 → no order with pk=0 → 404."""
        r = self.client.post(
            "/orders/agent/add-job/", data={}, content_type="application/json"
        )
        self.assertEqual(r.status_code, 404)

    def test_get_method_not_allowed(self):
        r = self.client.get("/orders/agent/add-job/")
        self.assertEqual(r.status_code, 405)

    def test_order_with_voided_items_still_queues(self):
        """Receipt is still generated when some items are voided: voided items excluded."""
        import base64
        order = self._make_order(qty=1)
        extra = MenuItem.objects.create(
            tenant=self.tenant, outlet=self.outlet,
            category=self.category, name="Coffee", price=30, gst_percentage=0,
        )
        OrderItem.objects.create(
            order=order, menu_item=extra, quantity=1, price=30,
            gst_percentage=0, total_price=30, status="voided",
        )
        r = self._add_job(order.id)
        self.assertEqual(r.status_code, 200)
        raw = base64.b64decode(PrintJob.objects.get(pk=r.json()["job_id"]).payload["data_b64"])
        self.assertGreater(len(raw), 0)


# ── poll edge cases ───────────────────────────────────────────────────────────

class PollEdgeCaseTests(PrintQueueBase):

    def test_jobs_returned_oldest_first(self):
        """Agent must process in the order jobs were enqueued."""
        from datetime import timedelta
        from django.utils import timezone
        order = self._make_order()
        now = timezone.now()
        job_ids = []
        for i in range(3):
            jid = self._add_job(order.id).json()["job_id"]
            job_ids.append(jid)
            # Spread timestamps: job_ids[0] oldest, job_ids[2] newest
            PrintJob.objects.filter(pk=jid).update(
                created_at=now - timedelta(seconds=(3 - i) * 10)
            )
        polled_ids = [j["id"] for j in self._poll().json()["jobs"]]
        self.assertEqual(polled_ids, job_ids)

    def test_exactly_5_jobs_at_boundary_all_returned(self):
        """Exactly 5 pending jobs → all 5 come back (boundary, not over-limited)."""
        order = self._make_order()
        for _ in range(5):
            self._add_job(order.id)
        self.assertEqual(len(self._poll().json()["jobs"]), 5)

    def test_data_b64_contains_escpos_cut_sequence(self):
        """Decoded base64 contains GS V (0x1D 0x56): the ESC/POS paper-cut command."""
        import base64
        order = self._make_order()
        self._add_job(order.id)
        raw = base64.b64decode(self._poll().json()["jobs"][0]["data_b64"])
        self.assertIn(b'\x1d\x56', raw, "ESC/POS cut sequence missing from receipt bytes")

    def test_post_method_not_allowed(self):
        r = self.client.post("/orders/agent/jobs/", headers=self._key())
        self.assertEqual(r.status_code, 405)

    def test_same_tenant_different_outlet_isolated(self):
        """Outlet B's key (same tenant) cannot see outlet A's pending jobs."""
        branch = Outlet.objects.create(tenant=self.tenant, name="Branch 2")
        from setup.models import KitchenStation, PaymentConfig
        KitchenStation.objects.create(
            tenant=self.tenant, outlet=branch, name="Cashier",
            is_default=True, is_active=True, printer_ip="192.168.1.200",
        )
        PaymentConfig.objects.create(tenant=self.tenant, outlet=branch, cash_enabled=True)
        branch_user = User.objects.create_user(
            username="branch2_staff", password="x",
            tenant=self.tenant, outlet=branch, role="owner",
        )
        cat  = MenuCategory.objects.create(tenant=self.tenant, outlet=branch, name="Food")
        item = MenuItem.objects.create(
            tenant=self.tenant, outlet=branch, category=cat,
            name="Dosa", price=50, gst_percentage=0,
        )
        branch_order = Order.objects.create(
            tenant=self.tenant, outlet=branch,
            created_by=branch_user, source="counter", status="open",
        )
        OrderItem.objects.create(
            order=branch_order, menu_item=item, quantity=1, price=50,
            gst_percentage=0, total_price=50,
        )
        branch_client = Client()
        branch_client.login(username="branch2_staff", password="x")
        branch_client.post(
            "/orders/agent/add-job/",
            data={"order_id": branch_order.id},
            content_type="application/json",
        )
        # Polling with OUR outlet's key should not reveal branch 2's job
        self.assertEqual(self._poll().json()["jobs"], [])


# ── done edge cases ───────────────────────────────────────────────────────────

class DoneEdgeCaseTests(PrintQueueBase):

    def test_failed_job_cannot_be_marked_done(self):
        """A job that failed is no longer pending: done returns 404, status unchanged."""
        order = self._make_order()
        job_id = self._add_job(order.id).json()["job_id"]
        self._poll()
        self._failed(job_id, error="printer offline")
        r = self._done(job_id)
        self.assertEqual(r.status_code, 404)
        self.assertEqual(PrintJob.objects.get(pk=job_id).status, PrintJob.FAILED)

    def test_get_method_not_allowed(self):
        order = self._make_order()
        job_id = self._add_job(order.id).json()["job_id"]
        r = self.client.get(
            f"/orders/agent/done/{job_id}/", headers=self._key()
        )
        self.assertEqual(r.status_code, 405)


# ── failed edge cases ─────────────────────────────────────────────────────────

class FailedEdgeCaseTests(PrintQueueBase):

    def test_failed_sets_done_at_timestamp(self):
        """done_at is stamped when a job fails: enables audit and dashboard queries."""
        order = self._make_order()
        job_id = self._add_job(order.id).json()["job_id"]
        self._poll()
        self._failed(job_id, error="timeout")
        self.assertIsNotNone(PrintJob.objects.get(pk=job_id).done_at)

    def test_wrong_outlet_key_same_tenant_silently_ignored(self):
        """Outlet B key (same tenant) cannot fail outlet A's job: 200 but job unchanged."""
        branch = Outlet.objects.create(tenant=self.tenant, name="Branch 3")
        order  = self._make_order()
        job_id = self._add_job(order.id).json()["job_id"]
        r = self._failed(job_id, key=str(branch.print_agent_key), error="wrong outlet")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(PrintJob.objects.get(pk=job_id).status, PrintJob.PENDING)

    def test_already_done_job_cannot_be_failed(self):
        """Marking a done job as failed does nothing: status stays DONE."""
        order  = self._make_order()
        job_id = self._add_job(order.id).json()["job_id"]
        self._poll()
        self._done(job_id)
        self._failed(job_id, error="late failure signal")
        self.assertEqual(PrintJob.objects.get(pk=job_id).status, PrintJob.DONE)

    def test_empty_error_body_stores_empty_string(self):
        """No error field in body → error_msg is '' not None: safe for DB NOT NULL."""
        order  = self._make_order()
        job_id = self._add_job(order.id).json()["job_id"]
        self._poll()
        self.client.post(
            f"/orders/agent/failed/{job_id}/", headers=self._key(),
            data={},
            content_type="application/json",
        )
        self.assertEqual(PrintJob.objects.get(pk=job_id).error_msg, "")


# ── Claim / race condition tests ──────────────────────────────────────────────

class ClaimTests(PrintQueueBase):
    """
    Verify atomic claim behaviour: poll transitions jobs PENDING → PROCESSING,
    preventing two devices from printing the same job.
    """

    def test_poll_sets_status_to_processing(self):
        """A polled job is immediately marked PROCESSING, not left as PENDING."""
        order  = self._make_order()
        job_id = self._add_job(order.id).json()["job_id"]
        self._poll()
        self.assertEqual(PrintJob.objects.get(pk=job_id).status, PrintJob.PROCESSING)

    def test_poll_sets_claimed_at(self):
        """claimed_at is stamped when a job is claimed so stale-reset can use it."""
        order  = self._make_order()
        job_id = self._add_job(order.id).json()["job_id"]
        self._poll()
        self.assertIsNotNone(PrintJob.objects.get(pk=job_id).claimed_at)

    def test_second_poll_returns_empty_when_job_claimed(self):
        """A device that already claimed a job is not served it again on the next poll."""
        order = self._make_order()
        self._add_job(order.id)
        self._poll()  # claims it → PROCESSING
        self.assertEqual(self._poll().json()["jobs"], [])

    def test_done_requires_processing_status(self):
        """Calling done without polling first (job still PENDING) returns 404."""
        order  = self._make_order()
        job_id = self._add_job(order.id).json()["job_id"]
        r = self._done(job_id)  # no poll → still PENDING
        self.assertEqual(r.status_code, 404)
        self.assertEqual(PrintJob.objects.get(pk=job_id).status, PrintJob.PENDING)

    def test_stale_processing_job_reset_on_next_poll(self):
        """A PROCESSING job with claimed_at > 2 min ago is reset to PENDING and re-served."""
        from datetime import timedelta
        from django.utils import timezone
        order  = self._make_order()
        job_id = self._add_job(order.id).json()["job_id"]
        self._poll()  # claims → PROCESSING
        # Backdate claimed_at to simulate a device that crashed mid-print
        PrintJob.objects.filter(pk=job_id).update(
            claimed_at=timezone.now() - timedelta(minutes=3)
        )
        # Next poll from any device should reset and re-claim it
        ids = [j["id"] for j in self._poll().json()["jobs"]]
        self.assertIn(job_id, ids)
        self.assertEqual(PrintJob.objects.get(pk=job_id).status, PrintJob.PROCESSING)

    def test_done_after_stale_reset_succeeds(self):
        """After a stale reset, the re-claiming device can successfully mark done."""
        from datetime import timedelta
        from django.utils import timezone
        order  = self._make_order()
        job_id = self._add_job(order.id).json()["job_id"]
        self._poll()
        PrintJob.objects.filter(pk=job_id).update(
            claimed_at=timezone.now() - timedelta(minutes=3)
        )
        self._poll()  # reset + re-claim
        r = self._done(job_id)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(PrintJob.objects.get(pk=job_id).status, PrintJob.DONE)


# ── Redis-gated poll: optimization + "never drop a job" correctness ────────────

class RedisGatedPollTests(PrintQueueBase):
    """
    The poll endpoint checks a per-outlet Redis flag before running the claim
    transaction, so idle polls cost one cache read instead of a DB transaction.
    These tests prove the optimization works AND, more importantly, that it
    never drops a receipt, which is the dangerous failure mode.
    """

    def setUp(self):
        super().setUp()
        from django.core.cache import cache
        cache.clear()  # LocMemCache persists across tests: start each test clean

    def _flag(self):
        from django.core.cache import cache
        return cache.get(PrintJob.pending_flag_key(self.outlet.id))

    # 1: creating a job arms the per-outlet flag (via PrintJob.save)
    def test_adding_a_job_arms_the_pending_flag(self):
        order = self._make_order()
        self._add_job(order.id)
        self.assertTrue(self._flag(), "creating a job must arm the per-outlet flag")

    # 2: the flag gates but does not block: a real job is still claimed
    def test_flagged_poll_claims_the_job(self):
        order  = self._make_order()
        job_id = self._add_job(order.id).json()["job_id"]
        ids = [j["id"] for j in self._poll().json()["jobs"]]
        self.assertIn(job_id, ids)
        self.assertEqual(PrintJob.objects.get(pk=job_id).status, PrintJob.PROCESSING)

    # 3: the flag stays armed while a job is in flight (PROCESSING)
    def test_flag_stays_armed_while_job_processing(self):
        order = self._make_order()
        self._add_job(order.id)
        self._poll()  # claims → PROCESSING
        self.assertTrue(self._flag(), "flag must stay armed while a job is processing")

    # 4: draining the queue clears the flag so polls go cheap again
    def test_flag_cleared_after_queue_drained(self):
        order  = self._make_order()
        job_id = self._add_job(order.id).json()["job_id"]
        self._poll()        # claim → PROCESSING
        self._done(job_id)  # complete
        self._poll()        # sees empty queue → must clear the flag
        self.assertFalse(self._flag(), "flag must clear once the queue is empty")

    # 5: the cheap path actually skips the claim transaction
    def test_idle_poll_skips_the_claim_transaction(self):
        from django.test import Client
        from django.test.utils import CaptureQueriesContext
        from django.db import connection
        from django.core.cache import cache

        anon = Client()  # the real agent isn't logged in → no session/user queries
        key  = str(self.outlet.print_agent_key)

        anon.get("/orders/agent/jobs/", headers={"X-Agent-Key": key})          # warm the sweep marker
        with CaptureQueriesContext(connection) as cheap:
            anon.get("/orders/agent/jobs/", headers={"X-Agent-Key": key})       # flag empty + swept → cheap

        cache.set(PrintJob.pending_flag_key(self.outlet.id), 1)  # force full path
        cache.delete(PrintJob.sweep_key(self.outlet.id))
        with CaptureQueriesContext(connection) as full:
            anon.get("/orders/agent/jobs/", headers={"X-Agent-Key": key})

        self.assertLess(len(cheap), len(full),
                        "an idle poll must issue fewer queries than a full poll")

    # 6: FAIL SAFE: a cache outage must never drop a job
    def test_cache_down_still_delivers_job(self):
        from unittest.mock import patch
        order  = self._make_order()
        job_id = self._add_job(order.id).json()["job_id"]
        with patch("printing.views.cache.get",
                   side_effect=Exception("redis down")):
            ids = [j["id"] for j in self._poll().json()["jobs"]]
        self.assertIn(job_id, ids, "a cache outage must not drop a print job")

    # 7: SAFETY SWEEP: a lost flag is recovered on the next sweep
    def test_lost_flag_recovered_by_sweep(self):
        from django.core.cache import cache
        order  = self._make_order()
        job_id = self._add_job(order.id).json()["job_id"]
        # Simulate a transient flag loss with no recent sweep
        cache.delete(PrintJob.pending_flag_key(self.outlet.id))
        cache.delete(PrintJob.sweep_key(self.outlet.id))
        ids = [j["id"] for j in self._poll().json()["jobs"]]
        self.assertIn(job_id, ids,
                      "the periodic sweep must recover a job whose flag was lost")

    # 8: isolation: one outlet's flag never satisfies another outlet's poll
    def test_flag_is_namespaced_per_outlet(self):
        from django.core.cache import cache
        order = self._make_order()
        self._add_job(order.id)
        # This outlet's flag is set…
        self.assertTrue(cache.get(PrintJob.pending_flag_key(self.outlet.id)))
        # …but a different outlet id has its own, independent (unset) flag.
        self.assertIsNone(cache.get(PrintJob.pending_flag_key(self.outlet.id + 9999)))


class CrossAppPrintJobFromSetupTest(PrintQueueBase):
    """
    Cross-app proof: setup/views/core_views.py::printer_test_print imports
    printing.models.PrintJob directly (a stale `from orders.models import
    PrintJob` left behind by the move would break this at request time, not
    at manage.py check time, since the import happens inside the function
    body). Reuses PrintQueueBase's fixture -- it already has a KitchenStation
    with printer_ip set, which printer_test_print requires.
    """

    def test_printer_test_print_queues_a_real_printjob_row(self):
        from django.urls import reverse

        before = PrintJob.objects.filter(outlet=self.outlet).count()

        resp = self.client.post(reverse("printer_test_print"))

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(PrintJob.objects.filter(outlet=self.outlet).count(), before + 1)
        job = PrintJob.objects.filter(outlet=self.outlet).latest("created_at")
        self.assertEqual(job.payload["network_host"], self.station.printer_ip)
        self.assertEqual(job.status, PrintJob.PENDING)
