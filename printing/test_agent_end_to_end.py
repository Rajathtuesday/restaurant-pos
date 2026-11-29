"""
The real print agent (agent/rasova_agent.py), started the way the Windows
sign-in start starts it (no arguments), collects this restaurant's print
queue from a live Rasova and sends the bytes to the printer.

Why (28 Nov 2026): the restaurant's address and key were only ever on the
command line, and the sign-in start ran the agent with no arguments, so a
counter PC set up with --install ran the local bridge only: not one queued
bill or KOT was ever collected by it. On the old agent this test waits for
a print that never comes.

A pretend printer listens on a free local port, as a thermal printer
listens on 9100; the agent's config lives in a temporary folder (APPDATA on
Windows, HOME elsewhere, where the agent looks); its local bridge opens on a
free port (RASOVA_AGENT_PORT), not the 8765 a real agent on this machine
may hold.

Run: python manage.py test printing.test_agent_end_to_end
"""
import base64
import json
import os
import shutil
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time

from django.conf import settings

from core.tests.browser import BrowserTestCase
from core.tests.test_tenant_walk import Restaurant
from printing.models import PrintJob
from tenants.models import Outlet

AGENT = os.path.join(settings.BASE_DIR, "agent", "rasova_agent.py")
BILL = b"\x1b@COPPER TAP\nTable 4  Rs 650\n\x1dV\x00"


class _PretendPrinter(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self):
        self.received = []
        super().__init__(("127.0.0.1", 0), _Take)


class _Take(socketserver.BaseRequestHandler):
    def handle(self):
        chunks = []
        while True:
            chunk = self.request.recv(65536)
            if not chunk:
                break
            chunks.append(chunk)
        self.server.received.append(b"".join(chunks))


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _until(check, seconds=30.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        time.sleep(0.2)
    return check()


# On BrowserTestCase for its live server and its gate: the agent polls every
# 2 seconds, and the gate makes the cleanup wait for a request still being
# answered before it empties the tables (no browser is opened here).
class TheSignInStartCollectsTheQueueTest(BrowserTestCase):
    def setUp(self):
        self.r = Restaurant("Copper", "e2e-copper")
        self.key = str(Outlet.objects.get(pk=self.r.outlet.pk).print_agent_key)

        self.printer = _PretendPrinter()
        threading.Thread(target=self.printer.serve_forever, daemon=True).start()
        self.addCleanup(self.printer.server_close)
        self.addCleanup(self.printer.shutdown)

        self.home = tempfile.mkdtemp(prefix="rasova_agent_e2e_")
        self.addCleanup(shutil.rmtree, self.home, True)
        config_dir = os.path.join(self.home, "Rasova") if sys.platform == "win32" else os.path.join(self.home, ".rasova")
        os.makedirs(config_dir)
        # What `rasova_agent.py --server ... --key ... --install` saves.
        with open(os.path.join(config_dir, "agent_config.json"), "w", encoding="utf-8") as f:
            json.dump({"version": 1, "printers": {}, "server": self.live_server_url, "key": self.key}, f)
        self.bridge_port = _free_port()

    def start_agent(self):
        env = {**os.environ, "APPDATA": self.home, "HOME": self.home, "USERPROFILE": self.home,
               "RASOVA_AGENT_PORT": str(self.bridge_port), "PYTHONUNBUFFERED": "1"}
        log = open(os.path.join(self.home, "agent_stdout.txt"), "wb")
        self.addCleanup(log.close)
        agent = subprocess.Popen([sys.executable, AGENT], env=env, stdout=log, stderr=subprocess.STDOUT,
                                 cwd=self.home)

        def stop():
            agent.terminate()
            try:
                agent.wait(timeout=10)
            except subprocess.TimeoutExpired:
                agent.kill()
                agent.wait(timeout=10)
        self.addCleanup(stop)
        return agent

    def agent_log(self):
        with open(os.path.join(self.home, "agent_stdout.txt"), "rb") as f:
            return f.read().decode("utf-8", "replace")[-3000:]

    def test_a_queued_bill_is_collected_and_printed_and_the_bridge_is_up_beside_it(self):
        port = self.printer.server_address[1]
        job = PrintJob.objects.create(tenant=self.r.tenant, outlet=self.r.outlet, payload={
            "network_host": "127.0.0.1", "network_port": port, "data_b64": base64.b64encode(BILL).decode(),
        })
        agent = self.start_agent()

        printed = _until(lambda: self.printer.received)
        self.assertEqual(printed, [BILL], "nothing reached the printer:\n" + self.agent_log())
        job.refresh_from_db()
        self.assertEqual(_until(lambda: PrintJob.objects.get(pk=job.pk).status == PrintJob.DONE), True,
                         "the job was printed but not reported done:\n" + self.agent_log())
        self.assertIsNotNone(Outlet.objects.get(pk=self.r.outlet.pk).print_agent_seen_at,
                             "Setup, Printers shows the PC as collecting")

        # Both jobs in one process: the local bridge answers on its port too.
        def bridge_up():
            try:
                socket.create_connection(("127.0.0.1", self.bridge_port), timeout=1).close()
                return True
            except OSError:
                return False
        self.assertTrue(_until(bridge_up, 15), "the local bridge is not listening:\n" + self.agent_log())
        self.assertIsNone(agent.poll(), "the agent is still running")

    def test_a_kot_sent_to_the_kitchen_comes_out_of_the_kitchen_printer(self):
        """29 Nov 2026: on rasova.net a KOT was sent from the server straight
        to the kitchen printer's address, which a server in a data centre
        cannot reach, so no KOT ever printed. Now it goes into the queue, and
        the counter PC's agent carries it to the kitchen printer."""
        from unittest import mock

        from kitchen.services.kot_service import create_kot
        from setup.models import KitchenStation

        kitchen = KitchenStation.objects.create(
            tenant=self.r.tenant, outlet=self.r.outlet, name="Kitchen", is_active=True,
            printer_ip="127.0.0.1", printer_port=self.printer.server_address[1])
        self.r.menu_item.station = kitchen
        self.r.menu_item.save(update_fields=["station"])
        self.r.order_item.status = "pending"
        self.r.order_item.save(update_fields=["status"])
        agent = self.start_agent()

        def dialled(host, *args, **kwargs):
            raise AssertionError(f"the server dialled the printer at {host} itself")

        with mock.patch("kitchen.services.kot_service.dispatch",
                        side_effect=lambda task, *a, **kw: task.apply(args=a, kwargs=kw)), \
             mock.patch("escpos.printer.Network", dialled):
            create_kot(self.r.owner, self.r.order)      # Send to kitchen

        printed = _until(lambda: self.printer.received)
        self.assertTrue(printed, "no KOT reached the kitchen printer:\n" + self.agent_log())
        kot = printed[0].decode("cp437", "replace")
        self.assertIn("Copper Paneer Tikka", kot)
        self.assertIn("Copper no onions", kot, "the dish's note is on the ticket")
        self.assertIsNone(agent.poll())

    def test_a_replaced_key_is_refused_and_the_agent_keeps_running_instead_of_exiting(self):
        from printing.services.status import replace_agent_key
        replace_agent_key(Outlet.objects.get(pk=self.r.outlet.pk))      # the saved key is now the old one
        agent = self.start_agent()
        self.assertTrue(_until(lambda: "does not accept this PC's print key" in self.agent_log(), 20),
                        "the refusal was not said:\n" + self.agent_log())
        time.sleep(3)
        self.assertIsNone(agent.poll(), "it waits for a new key instead of exiting into a 3-second restart loop")
