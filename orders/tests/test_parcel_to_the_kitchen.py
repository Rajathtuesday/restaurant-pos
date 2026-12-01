"""
The kitchen knows what leaves packed (1 Dec 2026).

Until then a dish ticked "Pack as Takeaway" reached the bill and stopped
there: the printed KOT read "1x [V] French Fries", the kitchen screen showed
nothing, and a walk-in eating in was headed "Takeaway" on the kitchen screen.

One rule (orders/services/parcel.py: order_goes_packed, dish_goes_packed,
parcel_banner) now feeds every KOT (printed and in the browser), the kitchen
screen and every list of an order's dishes:
  * a dish packed alone is marked under its own line;
  * an order whose every dish leaves packed (the Parcel button, a takeaway,
    a delivery app, the website) carries one banner instead.

Run: python manage.py test orders.tests.test_parcel_to_the_kitchen
"""
from django.test import SimpleTestCase

from kitchen.services.kot_service import create_kot
from orders.models import Order, OrderItem
from orders.tests.test_golden_receipts import RecordingPrinter
from orders.tests.test_packed_dishes import PackedDishBase
from printing.services.printing_service import PrintingService


class KitchenParcelBase(PackedDishBase):

    def app_order(self, source="zomato"):
        order = Order.objects.create(tenant=self.tenant, outlet=self.outlet, created_by=self.owner,
                                     source=source, status="open")
        for dish, qty in ((self.idli, 2), (self.dosa, 1)):
            OrderItem.objects.create(order=order, menu_item=dish, quantity=qty, price=dish.price,
                                     gst_percentage=dish.gst_percentage, total_price=dish.price * qty,
                                     status="pending")
        order.recalculate_totals()
        return order

    def kot_lines(self, order, width=32):
        [kot] = create_kot(None, order, print_on_create=False)
        printer = RecordingPrinter()
        PrintingService(chars_per_line=width)._print_kot_body(printer, order, kot)
        # each recorded line is "<style> |text|": the text the paper shows
        return [line.split("|", 1)[1].rsplit("|", 1)[0].rstrip() for line in printer.lines]

    def kitchen(self):
        answer = self.client.get("/kitchen-data/")
        self.assertEqual(answer.status_code, 200, answer.content)
        return answer.json()["kots"]


class PrintedKotTest(KitchenParcelBase):

    def test_a_dish_packed_alone_is_marked_under_its_own_line(self):
        order = self.send([(self.idli, 2, False), (self.dosa, 1, True)])
        lines = self.kot_lines(order)
        dosa = next(n for n, line in enumerate(lines) if "Dosa" in line)
        self.assertEqual(lines[dosa + 1], "   >> PARCEL <<", lines)
        self.assertEqual(sum("PARCEL" in line for line in lines), 1, "only the dosa, and no banner")

    def test_an_order_packed_by_the_button_carries_one_banner(self):
        order = self.send([(self.idli, 2, False), (self.dosa, 1, True)])
        self._toggle(order.id)
        order.refresh_from_db()
        lines = self.kot_lines(order)
        self.assertIn("*** PARCEL ***", lines)
        self.assertEqual(sum("PARCEL" in line for line in lines), 1, "no mark per dish under the banner")

    def test_an_app_order_names_the_app_on_its_banner(self):
        lines = self.kot_lines(self.app_order("zomato"))
        self.assertIn("*** PARCEL - ZOMATO ***", lines)
        lines = self.kot_lines(self.app_order("uber_eats"), width=32)
        self.assertIn("*** PARCEL - UBER EATS ***", lines, "fits a 58 mm roll")

    def test_a_dine_in_order_with_nothing_packed_says_nothing(self):
        order = self.send([(self.idli, 2, False), (self.dosa, 1, False)])
        self.assertFalse(any("PARCEL" in line for line in self.kot_lines(order)))

    def test_the_browser_printed_kot_says_the_same(self):
        # The receipt page carries the KOTs on a counter without a kitchen screen.
        from tenants.models import TenantFeatureOverride
        TenantFeatureOverride.objects.create(tenant=self.tenant, feature="kitchen_display", enabled=False)
        order = self.send([(self.idli, 2, False), (self.dosa, 1, True)])
        create_kot(None, order, print_on_create=False)
        html = self.client.get(f"/thermal-receipt/{order.id}/").content.decode()
        self.assertEqual(html.count('<div class="item-parcel">&gt;&gt; PARCEL &lt;&lt;</div>'), 1)
        self.assertNotIn('class="kot-parcel"', html)
        app = self.app_order("swiggy")
        create_kot(None, app, print_on_create=False)
        html = self.client.get(f"/thermal-receipt/{app.id}/").content.decode()
        self.assertIn('<div class="kot-parcel">*** PARCEL - SWIGGY ***</div>', html)
        self.assertNotIn('class="item-parcel"', html)


class KitchenScreenTest(KitchenParcelBase):

    def test_the_kitchen_screen_marks_the_packed_dish(self):
        order = self.send([(self.idli, 2, False), (self.dosa, 1, True)])
        create_kot(None, order, print_on_create=False)
        [ticket] = self.kitchen()
        self.assertIsNone(ticket["parcel"])
        self.assertEqual({i["name"]: i["parcel"] for i in ticket["items"]}, {"Idli": False, "Dosa": True})
        self.assertEqual(ticket["table"], "T1")

    def test_a_packed_order_carries_the_banner_on_the_kitchen_screen(self):
        create_kot(None, self.app_order("zomato"), print_on_create=False)
        [ticket] = self.kitchen()
        self.assertEqual(ticket["parcel"], "PARCEL - ZOMATO")
        self.assertTrue(all(i["parcel"] for i in ticket["items"]))
        self.assertEqual(ticket["table"], "Zomato", "it said Takeaway")

    def test_a_walk_in_eating_in_is_not_called_takeaway(self):
        order = Order.objects.create(tenant=self.tenant, outlet=self.outlet, created_by=self.owner,
                                     source="dine_in", status="open")
        OrderItem.objects.create(order=order, menu_item=self.idli, quantity=1, price=self.idli.price,
                                 gst_percentage=self.idli.gst_percentage, total_price=self.idli.price,
                                 status="pending")
        create_kot(None, order, print_on_create=False)
        [ticket] = self.kitchen()
        self.assertEqual((ticket["table"], ticket["parcel"]), ("Walk-in", None))


class DishListsTest(KitchenParcelBase):
    """Every list of an order's dishes the staff see carries the same mark."""

    def test_billing_the_running_order_and_live_orders_mark_the_packed_dish(self):
        order = self.send([(self.idli, 2, False), (self.dosa, 1, True)])
        expected = {"Idli": False, "Dosa": True}
        billing = self._running(order_id=order.id).json()
        self.assertEqual({i["name"]: i["parcel"] for i in billing["items"]}, expected)
        from tenants.models import TenantFeatureOverride
        TenantFeatureOverride.objects.update_or_create(tenant=self.tenant, feature="running_order",
                                                       defaults={"enabled": True})
        page = self.client.get(f"/order-data/{order.id}/")
        self.assertEqual(page.status_code, 200, page.content)
        self.assertEqual({i["name"]: i["parcel"] for i in page.json()["items"]}, expected)
        live = self.client.get("/live-orders/data/").json()
        [board] = [o for o in live["orders"] if o["id"] == order.id]
        self.assertEqual({i["name"]: i["parcel"] for i in board["items"]}, expected)


class PackedSourcesTest(SimpleTestCase):

    def test_every_delivery_app_and_the_website_go_out_packed(self):
        from orders.services.parcel import packed_sources
        # An app added to Order.OPERATOR_SOURCES is packed without a second list to keep.
        for source in Order.OPERATOR_SOURCES + ("takeaway", "web"):
            self.assertIn(source, packed_sources())
        for source in ("dine_in", "counter"):
            self.assertNotIn(source, packed_sources())

    def test_the_banner_words(self):
        from orders.services.parcel import parcel_banner
        self.assertEqual(parcel_banner(Order(source="takeaway")), "PARCEL")
        self.assertEqual(parcel_banner(Order(source="web")), "PARCEL - WEBSITE")
        self.assertEqual(parcel_banner(Order(source="dine_in", packed=True)), "PARCEL")
        self.assertIsNone(parcel_banner(Order(source="dine_in")))
        self.assertIsNone(parcel_banner(Order(source="counter")))
