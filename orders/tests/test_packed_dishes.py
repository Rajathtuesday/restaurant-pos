"""
A dish ticked "Pack as Takeaway" carries the parcel charge (30 Nov 2026).

Seen on tuesdays.rasova.net: a Lager Pint ticked "Pack as Takeaway" showed no
parcel charge, and the bill had none. Before this change:
  * "Pack as Takeaway" charged nothing: only the Parcel button did;
  * the button charged every dish in the order (five eaten in, one packed at
    Rs 20 a dish: Rs 120, not Rs 20), once, when pressed;
  * a dish added after the button was pressed was never charged;
  * pressing the button on an order that already had a charge turned it off.

The rule is now orders/services/parcel.py: every packed dish pays its packing
(its own charge, or the outlet's per item, or the outlet's once-per-order
charge once), locked when it is packed, and worked out from the live dishes
every time the bill is totalled.

Run: python manage.py test orders.tests.test_packed_dishes
"""
import importlib
import json
from decimal import Decimal as D

from django.apps import apps as django_apps

from orders.models import Order, OrderItem
from orders.tests.test_parcel_dispatch import ParcelBase


class PackedDishBase(ParcelBase):

    def send(self, lines, *, order_id=None):
        """Dishes sent from the billing screen: [(dish, quantity, packed)]."""
        payload = {"cart": [{"id": dish.id, "quantity": qty, "is_takeaway": packed} for dish, qty, packed in lines],
                   "table_id": self.table.id, "source": "dine_in"}
        if order_id:
            payload["order_id"] = order_id
        answer = self.client.post("/create-order/", data=json.dumps(payload), content_type="application/json")
        self.assertEqual(answer.status_code, 200, answer.content)
        return Order.objects.get(pk=answer.json()["order_id"])

    def charge(self, order):
        order.refresh_from_db()
        return order.parcel_surcharge

    def rate(self, amount, *, per_item=True):
        self.outlet.parcel_charge_amount = D(amount)
        self.outlet.parcel_charge_per_item = per_item
        self.outlet.save()


class PackAsTakeawayTest(PackedDishBase):

    def test_a_dish_packed_alone_carries_the_parcel_charge(self):
        order = self.send([(self.idli, 2, False), (self.dosa, 1, True)])
        self.assertEqual(self.charge(order), D("5.00"))
        order.refresh_from_db()
        # on the bill: the dishes, their GST and the parcel's (gst_total holds both), the charge
        self.assertEqual(order.parcel_tax, D("0.25"))
        self.assertEqual(order.grand_total, order.subtotal + order.gst_total + D("5.00") + order.round_off)
        running = self._running(order_id=order.id).json()
        self.assertEqual((running["parcel_on"], running["parcel_amount"]), (False, 5.0),
                         "the dish is packed, not the whole order")

    def test_only_the_packed_dish_pays_not_the_whole_table(self):
        self.rate("20")
        order = self.send([(self.idli, 3, False), (self.juice, 2, False), (self.dosa, 1, True)])
        self.assertEqual(self.charge(order), D("20.00"))

    def test_a_once_per_order_charge_is_paid_once_for_all_packed_dishes(self):
        self.rate("30", per_item=False)
        order = self.send([(self.idli, 2, True), (self.dosa, 1, True), (self.juice, 1, False)])
        self.assertEqual(self.charge(order), D("30.00"))
        self.send([(self.juice, 1, True)], order_id=order.id)
        self.assertEqual(self.charge(order), D("30.00"), "still once")
        self.assertTrue(self._running(order_id=order.id).json()["parcel_flat_paid"])

    def test_a_dish_with_its_own_charge_pays_its_own(self):
        self.dosa.parcel_charge = D("12")
        self.dosa.save()
        order = self.send([(self.dosa, 2, True), (self.idli, 1, True), (self.juice, 3, False)])
        self.assertEqual(self.charge(order), D("29.00"), "2 x 12 for the dosa, 5 for the idli")

    def test_a_dish_with_its_own_charge_and_a_once_per_order_charge(self):
        self.rate("30", per_item=False)
        self.dosa.parcel_charge = D("12")
        self.dosa.save()
        order = self.send([(self.dosa, 1, True)])
        self.assertEqual(self.charge(order), D("12.00"), "nothing the once-per-order charge covers yet")
        self.send([(self.idli, 1, True)], order_id=order.id)
        self.assertEqual(self.charge(order), D("42.00"))

    def test_the_parcel_gst_rate_is_copied_when_charging_starts_and_kept(self):
        self.outlet.parcel_gst_rate = D("18")
        self.outlet.save()
        order = self.send([(self.dosa, 1, True)])
        order.refresh_from_db()
        self.assertEqual((order.parcel_gst_rate, order.parcel_tax), (D("18.00"), D("0.90")))
        self.outlet.parcel_gst_rate = D("5")
        self.outlet.save()
        order.recalculate_totals()
        self.assertEqual(order.parcel_gst_rate, D("18.00"))


class ParcelButtonTest(PackedDishBase):

    def test_a_dish_added_after_the_button_is_charged_too(self):
        order = self.send([(self.idli, 2, False)])
        self.assertTrue(self._toggle(order.id).json()["parcel_on"])
        self.assertEqual(self.charge(order), D("10.00"))
        self.send([(self.dosa, 1, False)], order_id=order.id)
        self.assertEqual(self.charge(order), D("15.00"))

    def test_voiding_a_packed_dish_takes_its_charge_off(self):
        order = self.send([(self.idli, 2, False), (self.dosa, 1, False)])
        self._toggle(order.id)
        self.assertEqual(self.charge(order), D("15.00"))
        OrderItem.objects.filter(order=order, menu_item=self.dosa).update(status="voided")
        order.refresh_from_db()
        order.recalculate_totals()
        self.assertEqual(order.parcel_surcharge, D("10.00"))

    def test_the_charge_is_locked_when_a_dish_is_packed(self):
        order = self.send([(self.idli, 2, True)])
        self.rate("8")
        self.send([(self.dosa, 1, True)], order_id=order.id)
        self.assertEqual(self.charge(order), D("18.00"), "the idlis at the old 5, the dosa at the new 8")

    def test_the_button_packs_the_order_when_a_dish_already_carries_a_charge(self):
        order = self.send([(self.idli, 2, False), (self.dosa, 1, True)])
        answer = self._toggle(order.id).json()
        self.assertEqual((answer["parcel_on"], answer["parcel_amount"]), (True, 15.0))

    def test_unpacking_the_order_keeps_a_dish_packed_alone(self):
        order = self.send([(self.idli, 2, False), (self.dosa, 1, True)])
        self._toggle(order.id)
        answer = self._toggle(order.id).json()
        self.assertEqual((answer["parcel_on"], answer["parcel_amount"]), (False, 5.0))


class ChargeGivenAsOneAmountTest(PackedDishBase):

    def test_an_order_charged_before_today_keeps_its_amount(self):
        order = self._make_order([(self.idli, 2), (self.dosa, 1)])
        Order.objects.filter(pk=order.pk).update(parcel_surcharge=D("30"))
        migration = importlib.import_module("orders.migrations.0075_packed_dishes_carry_the_parcel_charge")
        migration.keep_every_parcel_charge_as_billed(django_apps, None)
        order.refresh_from_db()
        self.assertEqual((order.parcel_fixed, order.packed), (True, True))
        order.recalculate_totals()
        self.assertEqual(order.parcel_surcharge, D("30.00"), "kept exactly as billed")
        # pressed again, the button unpacks it, and from then on the dishes decide
        answer = self._toggle(order.id).json()
        self.assertEqual((answer["parcel_on"], answer["parcel_amount"]), (False, 0.0))
        self._toggle(order.id)
        self.assertEqual(self.charge(order), D("15.00"))


class BillingPageOffersTheChargeTest(PackedDishBase):

    def test_a_dish_with_its_own_charge_is_offered_when_the_outlet_charges_none(self):
        self.rate("0")
        self.dosa.parcel_charge = D("12")
        self.dosa.save()
        html = self.client.get("/billing/").content.decode()
        self.assertIn('class="summary-row parcel-row is-hidden"', html)
        self.assertIn('<span class="parcel-btn-text">Add Parcel</span>', html)

    def test_no_charge_anywhere_offers_none(self):
        self.rate("0")
        html = self.client.get("/billing/").content.decode()
        self.assertNotIn("parcel-row", html)
