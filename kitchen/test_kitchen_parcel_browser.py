"""
The kitchen screen in a real browser shows what leaves packed (1 Dec 2026).

A dish ticked "Pack as Takeaway" reached the bill and stopped there: the
kitchen screen showed nothing, so the cook could not tell what to pack. Now a
packed dish carries a PARCEL mark, and a Zomato order's ticket one banner
(orders/services/parcel.py, static/js/core/parcel_tag.js). Fails on the old
code: no mark, no banner, and the Zomato ticket was headed "Takeaway".

Skipped when Playwright or its Chromium isn't installed.

Run: python manage.py test kitchen.test_kitchen_parcel_browser
"""
from decimal import Decimal as D

from accounts.models import User
from core.tests.browser import BrowserTestCase
from kitchen.services.kot_service import create_kot
from kitchen.test_kitchen_browser import BOARD
from menu.models import MenuCategory, MenuItem
from orders.models import Order, OrderItem, Table
from tenants.models import Outlet, Tenant


class KitchenParcelBrowserTest(BrowserTestCase):

    def setUp(self):
        self.tenant = Tenant.objects.create(name="Parcel Kitchen", tenant_type="fine_dining")
        self.outlet = Outlet.objects.create(tenant=self.tenant, name="Main")
        self.chef = User.objects.create_user(username="parcel_chef", password="pw", role="chef",
                                             tenant=self.tenant, outlet=self.outlet)
        food = MenuCategory.objects.create(tenant=self.tenant, outlet=self.outlet, name="Food")
        self.fries = MenuItem.objects.create(tenant=self.tenant, outlet=self.outlet, category=food,
                                             name="French Fries", price=D("220"), gst_percentage=D("5"))
        self.paneer = MenuItem.objects.create(tenant=self.tenant, outlet=self.outlet, category=food,
                                              name="Paneer Tikka", price=D("360"), gst_percentage=D("5"))
        self.burger = MenuItem.objects.create(tenant=self.tenant, outlet=self.outlet, category=food,
                                              name="Copper Burger", price=D("450"), gst_percentage=D("5"))
        table = Table.objects.create(tenant=self.tenant, outlet=self.outlet, name="T4")
        self.order([(self.paneer, False), (self.fries, True)], table=table, source="dine_in")
        self.order([(self.burger, False)], source="zomato")

    def order(self, dishes, table=None, source="dine_in"):
        order = Order.objects.create(tenant=self.tenant, outlet=self.outlet, table=table, status="open",
                                     source=source, created_by=self.chef)
        for dish, packed in dishes:
            OrderItem.objects.create(order=order, menu_item=dish, quantity=1, price=dish.price,
                                     gst_percentage=dish.gst_percentage, total_price=dish.price,
                                     status="pending", is_takeaway=packed)
        create_kot(self.chef, order, print_on_create=False)

    def test_the_cook_sees_what_to_pack(self):
        out = self.run_page("/kitchen/", [
            ("board", BOARD + """
                await t.until(() => t.all(".order-card").length === 2);
                const mark = (dish) => Boolean(row(dish).querySelector(".parcel-tag"));
                const zomato = card("Copper Burger");
                const banner = zomato.querySelector(".parcel-banner");
                const style = banner ? getComputedStyle(banner) : null;
                return {
                  fries: mark("French Fries"), paneer: mark("Paneer Tikka"), burger: mark("Copper Burger"),
                  table: card("French Fries").querySelector(".table-name").textContent.trim(),
                  tableBanner: Boolean(card("French Fries").querySelector(".parcel-banner")),
                  zomato: zomato.querySelector(".table-name").textContent.trim(),
                  banner: banner ? banner.textContent.trim() : null,
                  shown: style ? style.display !== "none" && style.visibility !== "hidden" : false,
                };
            """),
        ], user=self.chef)
        self.assertEqual(out["errors"], [])
        self.assertEqual(out["results"]["board"], {
            "fries": True, "paneer": False, "burger": False, "table": "T4", "tableBanner": False,
            "zomato": "Zomato", "banner": "PARCEL - ZOMATO", "shown": True,
        })
