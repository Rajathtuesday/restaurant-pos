"""
On rasova.net every server-side print goes into the outlet's print queue,
for the counter PC's agent to carry to the printer; on a box it still goes
to the printer directly.

Why (29 Nov 2026): a station's printer is on the restaurant's own Wi-Fi
(192.168.x.x), which a server in a data centre cannot reach. Every KOT, the
counter's payment strip, Print bill from a PC and every reprint went from
the server's worker straight to that address, waited 3 seconds, and printed
nothing, ever. Only a phone's bill and a Test print went into the queue.
Found building the Docker print rig (md_files/counter_pc_docker_test/).

Each test fails on the old code: there the job never appears, and the
printer's address is dialled from the server instead.

Run: python manage.py test printing.test_prints_through_the_queue
"""
import base64
import json
from decimal import Decimal as D
from unittest import mock

from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.utils import timezone
from escpos.printer import Dummy

from accounts.models import User
from kitchen.models import KOTBatch
from kitchen.services.kot_service import create_kot
from menu.models import MenuCategory, MenuItem
from orders.models import Order, OrderItem, Table
from printing.models import PrintJob
from printing.tasks import print_bill_task, print_kot_task
from setup.models import KitchenStation
from tenants.models import Outlet, Tenant

COUNTER = ("127.0.0.1", 59101)       # nothing listens here: dialling it from the server fails at once
KITCHEN = ("127.0.0.1", 59102)


def run_now(task, *args, **kwargs):
    """dispatch() without a broker: the task runs here and now, as the worker would."""
    return task.apply(args=args, kwargs=kwargs)


class NoDialling:
    """escpos.printer.Network that fails the test if the server dials a printer."""
    def __init__(self, host, *args, **kwargs):
        raise AssertionError(f"the server dialled the printer at {host} itself")


class _Pub(TestCase):
    def setUp(self):
        cache.clear()
        self.tenant = Tenant.objects.create(name="Copper Queue", tenant_type="fine_dining")
        self.outlet = Outlet.objects.create(tenant=self.tenant, name="Main")
        self.owner = User.objects.create_user(username="cq_owner", password="pw", role="owner",
                                              tenant=self.tenant, outlet=self.outlet)
        self.counter = KitchenStation.objects.create(tenant=self.tenant, outlet=self.outlet, name="Counter",
                                                     is_default=True, is_active=True,
                                                     printer_ip=COUNTER[0], printer_port=COUNTER[1])
        self.kitchen = KitchenStation.objects.create(tenant=self.tenant, outlet=self.outlet, name="Kitchen",
                                                     is_active=True, printer_ip=KITCHEN[0], printer_port=KITCHEN[1])
        self.bar = KitchenStation.objects.create(tenant=self.tenant, outlet=self.outlet, name="Bar", is_active=True)
        food = MenuCategory.objects.create(tenant=self.tenant, outlet=self.outlet, name="Food")
        self.wings = MenuItem.objects.create(tenant=self.tenant, outlet=self.outlet, category=food,
                                             name="Chicken Wings", price=D("380"), gst_percentage=D("0"),
                                             station=self.kitchen)
        self.lager = MenuItem.objects.create(tenant=self.tenant, outlet=self.outlet, category=food,
                                             name="Lager Pint", price=D("320"), gst_percentage=D("0"),
                                             station=self.bar)
        table = Table.objects.create(tenant=self.tenant, outlet=self.outlet, name="Booth 4")
        self.order = Order.objects.create(tenant=self.tenant, outlet=self.outlet, table=table, status="open",
                                          source="dine_in", created_by=self.owner)
        for dish in (self.wings, self.lager):
            OrderItem.objects.create(order=self.order, menu_item=dish, quantity=2, price=dish.price,
                                     gst_percentage=D("0"), total_price=dish.price * 2, status="pending")

    def send_to_kitchen(self):
        with mock.patch("kitchen.services.kot_service.dispatch", side_effect=run_now), \
             mock.patch("escpos.printer.Network", NoDialling), \
             self.captureOnCommitCallbacks(execute=True):
            create_kot(self.owner, self.order)

    def jobs(self):
        return list(PrintJob.objects.filter(outlet=self.outlet).order_by("id"))

    @staticmethod
    def paper(job):
        return base64.b64decode(job.payload["data_b64"]).decode("cp437", "replace")

    @staticmethod
    def address(job):
        return job.payload["network_host"], job.payload["network_port"]


class AKotGoesInTheQueueTest(_Pub):
    def test_each_station_s_kot_is_queued_for_its_own_printer(self):
        self.send_to_kitchen()
        jobs = self.jobs()
        self.assertEqual([self.address(j) for j in jobs], [KITCHEN, COUNTER],
                         "Wings to the kitchen printer; the Bar, with no printer, to the counter printer")
        self.assertIn("Chicken Wings", self.paper(jobs[0]))
        self.assertNotIn("Lager", self.paper(jobs[0]))
        self.assertIn("Lager Pint", self.paper(jobs[1]))
        for job in jobs:
            self.assertEqual((job.tenant_id, job.outlet_id, job.status), (self.tenant.id, self.outlet.id, PrintJob.PENDING))

    def test_the_counter_pc_agent_collects_it_with_the_key(self):
        self.send_to_kitchen()
        answer = Client().get("/orders/agent/jobs/", HTTP_X_AGENT_KEY=str(self.outlet.print_agent_key)).json()
        self.assertEqual({(j["network_host"], j["network_port"]) for j in answer["jobs"]}, {KITCHEN, COUNTER})

    def test_a_task_run_twice_queues_the_kot_once(self):
        # A Celery retry after the job was queued must not print it twice.
        kot = KOTBatch.objects.create(tenant=self.tenant, outlet=self.outlet, order=self.order,
                                      station=self.kitchen, kot_number=99)
        with mock.patch("escpos.printer.Network", NoDialling):
            self.assertTrue(print_kot_task.apply(args=(self.kitchen.id, self.order.id, kot.id)).get())
            self.assertTrue(print_kot_task.apply(args=(self.kitchen.id, self.order.id, kot.id)).get())
        self.assertEqual(len(self.jobs()), 1)


class EveryServerPrintGoesInTheQueueTest(_Pub):
    def client_as_owner(self):
        c = Client()
        c.force_login(self.owner)
        return c

    def test_print_bill_from_a_pc_is_queued_for_the_counter_printer(self):
        with mock.patch("escpos.printer.Network", NoDialling):
            response = self.client_as_owner().post(f"/print-bill/{self.order.id}/")
        self.assertEqual(response.json(), {"success": True, "message": "Bill and KOTs sent to the printer"})
        [job] = self.jobs()
        self.assertEqual(self.address(job), COUNTER)
        self.assertIn("Booth 4", self.paper(job))

    def test_the_payment_strip_is_queued(self):
        with mock.patch("escpos.printer.Network", NoDialling):
            self.assertTrue(print_bill_task.apply(args=(self.order.id, self.counter.id)).get())
        [job] = self.jobs()
        self.assertEqual(self.address(job), COUNTER)

    def test_a_reprinted_kot_is_queued_at_its_station_s_paper_width(self):
        KitchenStation.objects.filter(pk=self.kitchen.pk).update(paper_width_mm=58)   # 32 characters a line
        kot = KOTBatch.objects.create(tenant=self.tenant, outlet=self.outlet, order=self.order,
                                      station=self.kitchen, kot_number=12)
        with mock.patch("escpos.printer.Network", NoDialling):
            response = self.client_as_owner().post(f"/print-kot/{kot.id}/")
        self.assertEqual(response.status_code, 200, response.content)
        [job] = self.jobs()
        self.assertEqual(self.address(job), KITCHEN)
        widest = max(len(line) for line in self.paper(job).splitlines())
        self.assertLessEqual(widest, 40, "printed as on an 80 mm roll: the station's 32 characters were ignored")

    def test_a_print_that_fails_while_drawing_queues_nothing(self):
        with mock.patch("printing.services.printing_service.PrintingService._print_kot_body",
                        side_effect=RuntimeError("bad dish")):
            from printing.services.printing_service import PrintingService
            kot = KOTBatch.objects.create(tenant=self.tenant, outlet=self.outlet, order=self.order,
                                          station=self.kitchen, kot_number=13)
            self.assertFalse(PrintingService.for_station(self.kitchen).print_kot(self.order, kot))
        self.assertEqual(self.jobs(), [])


class CapturedNetwork(Dummy):
    """escpos.printer.Network, but the bytes stay here."""
    dialled = []

    def __init__(self, host, port=9100, timeout=3, *args, **kwargs):
        super().__init__()
        CapturedNetwork.dialled.append((host, port))


class ABoxStillPrintsDirectlyTest(_Pub):
    def test_on_a_box_the_kot_goes_straight_to_the_printer(self):
        CapturedNetwork.dialled = []
        with override_settings(BOX=True, ALLOWED_HOSTS=["*"]):
            from box.models import BoxState
            BoxState.objects.update_or_create(pk=1, defaults={"setup_done_at": timezone.now()})
            with mock.patch("kitchen.services.kot_service.dispatch", side_effect=run_now), \
                 mock.patch("escpos.printer.Network", CapturedNetwork), \
                 self.captureOnCommitCallbacks(execute=True):
                create_kot(self.owner, self.order)
        self.assertEqual(sorted(CapturedNetwork.dialled), sorted([KITCHEN, COUNTER]))
        self.assertEqual(self.jobs(), [], "the box's own printers are on its network: no queue")


class TheQueueJobIsWhatThePrinterWouldHaveGotTest(_Pub):
    def test_the_bytes_queued_are_the_bytes_a_direct_print_sends(self):
        from printing.services.printing_service import PrintingService
        kot = KOTBatch.objects.create(tenant=self.tenant, outlet=self.outlet, order=self.order,
                                      station=self.kitchen, kot_number=21)
        CapturedNetwork.dialled = []
        direct = {}

        class Keep(CapturedNetwork):
            def __init__(self, *a, **kw):
                super().__init__(*a, **kw)
                direct["printer"] = self

        with mock.patch("escpos.printer.Network", Keep):
            sent = PrintingService(printer_type="network", host=KITCHEN[0], port=KITCHEN[1]).print_kot(self.order, kot)
        self.assertTrue(sent)
        self.assertTrue(PrintingService.for_station(self.kitchen).print_kot(self.order, kot))
        [job] = self.jobs()
        queued = base64.b64decode(job.payload["data_b64"])
        self.assertEqual(json.dumps(queued.decode("latin-1")), json.dumps(direct["printer"].output.decode("latin-1")))
