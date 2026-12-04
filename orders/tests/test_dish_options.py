"""
A dish's options (modifier groups) keep one rule everywhere: the staff
screens, the guest QR menu and the order service read it from
menu/services/dish_options.py.

Why (4 Dec 2026, an outside review of the phone order screen, then the
code): a group marked required showed a red * on the staff sheet, but Add
to Order went through with nothing picked; the token counter's one tap
skipped the sheet altogether; the server never looked at is_required or
max_select, and took any option of the restaurant's, offered by that dish
or not. A dish whose size is "Pick 1, required" reached the kitchen with no
size. The QR page alone kept the required rule, in its JavaScript, and it
showed groups that were switched off; the staff sheet showed switched-off
groups and groups with nothing to pick.

Run: python manage.py test orders.tests.test_dish_options
"""
import json
from decimal import Decimal as D

from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from menu.models import MenuCategory, MenuItem, MenuItemModifierGroup, Modifier, ModifierGroup
from menu.services.dish_options import PickRefused, checked_picks, offered_groups, screen_options
from menu.views.customer_views import _build_modifier_data
from orders.exceptions import ModifierError
from django.db import connection
from django.test.utils import CaptureQueriesContext

from orders.models import Order, OrderItemModifier, Table
from orders.services.order_service import add_items_to_order
from tenants.models import Outlet, Tenant, TenantFeatureOverride


class DishOptionsBase(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name="Options", tenant_type="fine_dining")
        self.outlet = Outlet.objects.create(tenant=self.tenant, name="Main")
        self.owner = User.objects.create_user(username="options_owner", password="x", tenant=self.tenant,
                                              outlet=self.outlet, role="owner")
        food = MenuCategory.objects.create(tenant=self.tenant, outlet=self.outlet, name="Food")
        self.dosa = self.dish(food, "Masala Dosa", "120")
        self.coffee = self.dish(food, "Filter Coffee", "40")
        self.plain = self.dish(food, "Idli", "50")

        # Masala Dosa: a required size (pick 1), optional extras (up to 2)
        self.size = self.group("Size", required=True, most=1)
        self.small = self.option(self.size, "Small", "0")
        self.large = self.option(self.size, "Large", "40")
        self.extras = self.group("Extras", most=2)
        self.ghee = self.option(self.extras, "Ghee", "20")
        self.cheese = self.option(self.extras, "Cheese", "30")
        self.onion = self.option(self.extras, "Onion", "10")
        self.link(self.dosa, self.size, self.extras)

        # Filter Coffee: a sugar group of its own
        self.sugar = self.group("Sugar", required=True)
        self.less = self.option(self.sugar, "Less sugar", "0")
        self.link(self.coffee, self.sugar)
        self.table = Table.objects.create(tenant=self.tenant, outlet=self.outlet, name="T1")

    def dish(self, category, name, price):
        return MenuItem.objects.create(tenant=self.tenant, outlet=self.outlet, category=category,
                                       name=name, price=D(price), gst_percentage=D("5"))

    def group(self, name, required=False, most=1):
        return ModifierGroup.objects.create(tenant=self.tenant, outlet=self.outlet, name=name,
                                            is_required=required, max_select=most)

    def option(self, group, name, price):
        return Modifier.objects.create(group=group, name=name, price=D(price))

    def link(self, item, *groups):
        for g in groups:
            MenuItemModifierGroup.objects.create(menu_item=item, modifier_group=g)

    def names(self, item):
        return [(g.name, [m.name for m in options]) for g, options in offered_groups(item)]


class TheRuleTest(DishOptionsBase):

    def test_a_required_group_needs_a_pick(self):
        with self.assertRaisesMessage(PickRefused, 'Masala Dosa: please choose an option for "Size".'):
            checked_picks(self.dosa, [self.ghee.id])
        self.assertEqual(checked_picks(self.dosa, [self.large.id, self.ghee.id]), [self.large, self.ghee])

    def test_a_group_takes_no_more_than_its_limit(self):
        with self.assertRaisesMessage(PickRefused, 'Masala Dosa: "Size" takes at most 1 option.'):
            checked_picks(self.dosa, [self.small.id, self.large.id])
        with self.assertRaisesMessage(PickRefused, 'Masala Dosa: "Extras" takes at most 2 options.'):
            checked_picks(self.dosa, [self.small.id, self.ghee.id, self.cheese.id, self.onion.id])

    def test_an_option_of_another_dish_is_refused(self):
        # the restaurant's own option, but Filter Coffee's, not the dosa's
        with self.assertRaisesMessage(PickRefused, "That option is not offered for Masala Dosa."):
            checked_picks(self.dosa, [self.small.id, self.less.id])
        with self.assertRaisesMessage(PickRefused, "That option is not offered for Idli."):
            checked_picks(self.plain, [self.ghee.id])

    def test_an_option_picked_twice_is_refused(self):
        with self.assertRaisesMessage(PickRefused, "Ghee is picked twice for Masala Dosa."):
            checked_picks(self.dosa, [self.small.id, self.ghee.id, self.ghee.id])

    def test_a_switched_off_group_is_not_offered_and_asks_nothing(self):
        self.size.is_active = False
        self.size.save()
        self.assertEqual(self.names(self.dosa), [("Extras", ["Cheese", "Ghee", "Onion"])])
        self.assertEqual(checked_picks(self.dosa, []), [])            # its "required" is gone with it
        with self.assertRaisesMessage(PickRefused, "That option is not offered for Masala Dosa."):
            checked_picks(self.dosa, [self.small.id])

    def test_a_group_with_nothing_to_pick_is_not_offered(self):
        Modifier.objects.filter(group=self.size).update(is_active=False)
        self.assertEqual([name for name, _ in self.names(self.dosa)], ["Extras"])
        self.assertEqual(checked_picks(self.dosa, []), [])            # never a size it cannot have

    def test_a_switched_off_option_is_not_offered(self):
        self.large.is_active = False
        self.large.save()
        self.assertEqual(self.names(self.dosa)[1], ("Size", ["Small"]))
        with self.assertRaisesMessage(PickRefused, "That option is not offered for Masala Dosa."):
            checked_picks(self.dosa, [self.large.id])

    def test_without_the_modifiers_feature_no_dish_offers_anything(self):
        TenantFeatureOverride.objects.create(tenant=self.tenant, feature="modifiers", enabled=False)
        self.tenant.refresh_from_db()
        dosa = MenuItem.objects.get(id=self.dosa.id)
        self.assertEqual(offered_groups(dosa), [])
        self.assertEqual(screen_options(Outlet.objects.get(id=self.outlet.id)), {"groups": {}, "dishes": {}})
        self.assertEqual(checked_picks(dosa, []), [])
        with self.assertRaises(PickRefused):
            checked_picks(dosa, [self.small.id])

    def test_the_page_map_agrees_with_the_rule(self):
        """screen_options() is what the order screens carry in the page; the
        order service keeps offered_groups(). One rule: they must agree, also
        after a group is switched off or emptied."""
        def agree():
            page = screen_options(self.outlet)
            shown = {dish: [(page["groups"][g]["group_name"], [m["name"] for m in page["groups"][g]["modifiers"]])
                            for g in groups] for dish, groups in page["dishes"].items()}
            rule = {i.id: self.names(i) for i in MenuItem.objects.filter(outlet=self.outlet) if offered_groups(i)}
            self.assertEqual(shown, rule)
            return set(shown)
        self.assertEqual(agree(), {self.dosa.id, self.coffee.id})
        self.sugar.is_active = False
        self.sugar.save()
        self.assertEqual(agree(), {self.dosa.id})
        Modifier.objects.filter(group__in=[self.size, self.extras]).update(is_active=False)
        self.assertEqual(agree(), set())

    def test_the_page_map_sends_each_group_once(self):
        """Size is offered by the dosa and the coffee: one copy in the page."""
        self.link(self.coffee, self.size)
        page = screen_options(self.outlet)
        self.assertEqual(page["dishes"][self.coffee.id], [self.size.id, self.sugar.id])
        self.assertEqual(sorted(page["groups"]), sorted([self.size.id, self.extras.id, self.sugar.id]))
        self.assertEqual(page["groups"][self.size.id], {
            "group_id": self.size.id, "group_name": "Size", "is_required": True, "max_select": 1,
            "modifiers": [{"id": self.large.id, "name": "Large", "price": 40.0},
                          {"id": self.small.id, "name": "Small", "price": 0.0}],
        })

    def test_the_page_map_costs_the_same_queries_for_a_bigger_menu(self):
        def queries():
            outlet = Outlet.objects.get(id=self.outlet.id)       # no cached feature lookups
            with CaptureQueriesContext(connection) as seen:
                screen_options(outlet)
            return len(seen)
        small = queries()
        food = MenuCategory.objects.get(outlet=self.outlet)
        for n in range(15):
            self.link(self.dish(food, f"Uttapam {n}", "90"), self.size, self.extras)
        self.assertEqual(queries(), small)

    def test_groups_come_in_their_display_order(self):
        self.extras.display_order = -1
        self.extras.save()
        self.assertEqual([name for name, _ in self.names(self.dosa)], ["Extras", "Size"])


class TheOrderServiceKeepsItTest(DishOptionsBase):
    """Staff and guests go through add_items_to_order: both meet the rule."""

    def order(self):
        return Order.objects.create(tenant=self.tenant, outlet=self.outlet, table=self.table, status="open")

    def test_staff_cannot_send_a_dish_without_its_required_size(self):
        with self.assertRaisesMessage(ModifierError, 'Masala Dosa: please choose an option for "Size".'):
            add_items_to_order(self.owner, self.order(), [{"id": self.dosa.id, "quantity": 1, "modifiers": []}])
        self.assertFalse(Order.objects.filter(items__isnull=False).exists())   # nothing half written

    def test_a_guest_cannot_either(self):
        with self.assertRaises(ModifierError):
            add_items_to_order(None, self.order(), [{"id": self.dosa.id, "quantity": 1,
                                                     "modifiers": [self.ghee.id]}],
                               tenant=self.tenant, outlet=self.outlet)

    def test_an_option_of_another_dish_never_lands_on_the_bill(self):
        with self.assertRaises(ModifierError):
            add_items_to_order(self.owner, self.order(), [{"id": self.dosa.id, "quantity": 1,
                                                           "modifiers": [self.small.id, self.less.id]}])
        self.assertEqual(OrderItemModifier.objects.count(), 0)

    def test_a_dish_with_its_picks_is_written_with_their_prices(self):
        order = self.order()
        add_items_to_order(self.owner, order, [{"id": self.dosa.id, "quantity": 2,
                                                "modifiers": [self.large.id, self.cheese.id]}])
        line = order.items.get()
        self.assertEqual(sorted((m.name, m.price) for m in line.modifiers.all()),
                         [("Cheese", D("30.00")), ("Large", D("40.00"))])
        self.assertEqual(line.total_price, D("380.00"))           # (120 + 40 + 30) x 2

    def test_the_create_order_address_answers_with_the_words(self):
        self.client.force_login(self.owner)
        resp = self.client.post(reverse("create-order"), data=json.dumps({
            "table_id": self.table.id, "source": "dine_in",
            "cart": [{"id": self.dosa.id, "quantity": 1, "modifiers": [self.ghee.id]}],
        }), content_type="application/json")
        self.assertEqual(resp.status_code, 400)
        self.assertIn('please choose an option for \\"Size\\"', resp.content.decode())


class EveryScreenShowsTheSameOptionsTest(DishOptionsBase):

    def test_the_order_screens_carry_the_options_in_the_page(self):
        """The sheet reads them from the page: no request per tap, and
        offline a dish never opened before still shows its size. A dish
        with options has no + on its card (it always asks); a plain one has."""
        self.client.force_login(self.owner)
        page = self.client.get(reverse("billing-view"))
        data = page.context["page_data"]["options"]
        self.assertEqual(data["dishes"], {self.dosa.id: [self.extras.id, self.size.id],
                                          self.coffee.id: [self.sugar.id]})
        html = page.content.decode()
        self.assertNotIn('aria-label="Add one Masala Dosa"', html)
        self.assertIn('aria-label="Add one Idli"', html)
        self.assertNotIn("item_modifiers", str(page.context["page_data"]["urls"]))

    def test_the_staff_sheet_shows_only_what_the_dish_offers(self):
        self.extras.is_active = False                     # switched off: the sheet showed it
        self.extras.save()
        empty = self.group("Empty", required=True)        # nothing to pick: the sheet showed it
        self.link(self.dosa, empty)
        self.client.force_login(self.owner)
        groups = self.client.get(reverse("menu_item_modifiers", args=[self.dosa.id])).json()["groups"]
        self.assertEqual([(g["group_name"], g["is_required"], [m["name"] for m in g["modifiers"]]) for g in groups],
                         [("Size", True, ["Large", "Small"])])   # options by display order, then name

    def test_the_qr_menu_hides_a_switched_off_group(self):
        self.extras.is_active = False                     # the QR menu showed this one
        self.extras.save()
        categories = MenuCategory.objects.filter(outlet=self.outlet).prefetch_related(
            "items", "items__modifier_groups__modifier_group__modifiers")
        data = _build_modifier_data(categories)
        self.assertEqual([g["name"] for g in data[str(self.dosa.id)]], ["Size"])
        self.assertNotIn(str(self.plain.id), data)
