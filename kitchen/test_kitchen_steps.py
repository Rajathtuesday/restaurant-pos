"""
A kitchen tap for a step the dish has already taken is answered as done,
and a step it cannot take is refused in kitchen words.

Why (28 Nov 2026, Tuesdays, production log): a cook's phone on a slow link
was a few seconds behind. A Ready tap on a Glenfiddich went through, the
board kept showing Ready, and the next two taps each got
"400: Invalid state constraint: Item is not 'preparing'." A Bump sent in
the same second found the dish already ready and logged it as a failure.
The cook wanted the dish ready, and it was.

kitchen.services.kitchen_service._should_move decides; nothing is written
for a step already taken (no second "is ready" message for the waiter, no
second table change).

Run: python manage.py test kitchen.test_kitchen_steps
"""
from django.urls import reverse

from kitchen.models import KitchenMessage
from kitchen.services.kitchen_service import set_item_preparing, set_item_ready, set_item_served
from kitchen.services.kot_service import create_kot
from kitchen.tests import _Base


class _Cooking(_Base):
    def setUp(self):
        super().setUp()
        create_kot(self.owner, self.order)
        self.order_item.refresh_from_db()
        self.assertEqual(self.order_item.status, "sent")
        self.chef_client = self._login(self.chef)

    def at(self, status):
        self.order_item.status = status
        self.order_item.save(update_fields=["status"])

    def tap(self, url_name):
        return self.chef_client.post(reverse(url_name, args=[self.order_item.id]))

    def status(self):
        self.order_item.refresh_from_db()
        return self.order_item.status


class AStepAlreadyTakenIsDoneTest(_Cooking):
    def test_ready_tapped_again_on_a_ready_dish_is_ok_and_tells_the_waiter_once(self):
        self.at("preparing")
        self.assertEqual(self.tap("mark-ready").status_code, 200)
        again = self.tap("mark-ready")
        self.assertEqual((again.status_code, again.json()), (200, {"success": True}))
        self.assertEqual(self.status(), "ready")
        self.assertEqual(KitchenMessage.objects.filter(order=self.order).count(), 1,
                         "one 'Burger is ready' for the waiter, not one per tap")

    def test_ready_on_a_dish_already_served_is_ok_and_leaves_it_served(self):
        self.at("served")
        self.assertEqual(self.tap("mark-ready").status_code, 200)
        self.assertEqual(self.status(), "served")
        self.assertFalse(KitchenMessage.objects.filter(order=self.order).exists())

    def test_start_on_a_dish_already_cooking_or_further_is_ok(self):
        for status in ("preparing", "ready", "served"):
            with self.subTest(status=status):
                self.at(status)
                self.assertEqual(self.tap("item-start").status_code, 200)
                self.assertEqual(self.status(), status, "a late Start never moves a dish back")

    def test_serve_tapped_twice_is_ok(self):
        self.at("ready")
        waiter = self._login(self.waiter)
        for _ in range(2):
            self.assertEqual(waiter.post(reverse("serve-item", args=[self.order_item.id])).status_code, 200)
        self.assertEqual(self.status(), "served")

    def test_the_steps_say_whether_the_dish_moved(self):
        self.at("preparing")
        self.assertIs(set_item_ready(self.chef, self.order_item.id), True)
        self.assertIs(set_item_ready(self.chef, self.order_item.id), False)
        self.assertIs(set_item_preparing(self.chef, self.order_item.id), False)
        self.assertIs(set_item_served(self.chef, self.order_item.id), True)
        self.assertIs(set_item_served(self.chef, self.order_item.id), False)


class BumpCountsWhatItMovedTest(_Cooking):
    def test_bump_moves_the_dishes_being_cooked_and_counts_them(self):
        self.at("preparing")
        resp = self.chef_client.post(reverse("bump-kot", args=[self.order_item.kot_id]))
        self.assertEqual(resp.json(), {"success": True, "bumped": 1, "not_started": 0})
        self.assertEqual(self.status(), "ready")

    def test_a_ready_tap_that_got_there_first_is_not_a_bump_failure(self):
        # The same second as the bump, a Ready tap already moved the dish:
        # the bump's own step finds it ready and counts nothing, no warning.
        self.at("ready")
        with self.assertNoLogs("pos.orders", level="WARNING"):
            moved = set_item_ready(self.chef, self.order_item.id)
        self.assertIs(moved, False)


class _Bumping(_Cooking):
    def second_dish(self, status):
        from orders.models import OrderItem
        item = OrderItem.objects.create(order=self.order, menu_item=self.item, quantity=1, price=100,
                                        gst_percentage=5, total_price=105, status=status, kot=self.order_item.kot)
        return item

    def bump_answer(self):
        return self.chef_client.post(reverse("bump-kot", args=[self.order_item.kot_id]))

    def bump(self):
        return self.bump_answer().json()


class BumpMeansAllReadyTest(_Bumping):
    """At an outlet whose BUMP readies every dish (Setup > Outlet, What BUMP
    Does: "all"), it readies every dish on the ticket, started or not
    (2 Dec 2026, decision D1 of md_files/rasova_review_fix_plan_2026-12-02.md).

    Why: on tuesdays.rasova.net a Bump on a ticket nobody had started
    answered {"success": true, "bumped": 0}: the dish stayed at Start Prep and
    the waiter was never told. In a rush a cook cooks without tapping Start
    Prep on every dish; the button says All Ready, and here it is."""

    def setUp(self):
        super().setUp()
        self.outlet.bump_readies = "all"
        self.outlet.save(update_fields=["bump_readies"])

    def test_a_ticket_nobody_started_is_all_ready_and_the_waiter_is_told(self):
        self.assertEqual(self.bump(), {"success": True, "bumped": 1, "not_started": 0})
        self.assertEqual(self.status(), "ready")
        self.assertEqual(list(KitchenMessage.objects.filter(order=self.order).values_list("message", flat=True)),
                         ["Burger is ready"])

    def test_a_ticket_half_started_is_all_ready(self):
        cooking = self.second_dish("preparing")
        self.assertEqual(self.bump(), {"success": True, "bumped": 2, "not_started": 0})
        cooking.refresh_from_db()
        self.assertEqual((self.status(), cooking.status), ("ready", "ready"))
        self.assertEqual(KitchenMessage.objects.filter(order=self.order).count(), 2)

    def test_a_second_bump_moves_nothing_and_says_nothing_again(self):
        self.bump()
        self.assertEqual(self.bump(), {"success": True, "bumped": 0, "not_started": 0})
        self.assertEqual(KitchenMessage.objects.filter(order=self.order).count(), 1)

    def test_bump_leaves_what_is_not_the_kitchens_alone(self):
        # A guest's QR dish waiting for a yes, or a cancelled one, is not
        # cooked by a Bump.
        waiting, cancelled = self.second_dish("review"), self.second_dish("voided")
        self.assertEqual(self.bump(), {"success": True, "bumped": 1, "not_started": 0})
        for item, was in ((waiting, "review"), (cancelled, "voided")):
            item.refresh_from_db()
            self.assertEqual(item.status, was)


class BumpReadiesOnlyStartedTest(_Bumping):
    """At an outlet that keeps Start Prep first (What BUMP Does: "started",
    every outlet's default), BUMP readies only the dishes being made. A
    ticket with nothing started is refused with words: the old answer,
    {"success": true, "bumped": 0}, told the cook nothing (2 Dec 2026)."""

    def test_every_outlet_starts_with_start_prep_first(self):
        from tenants.models import Outlet
        self.assertEqual(self.outlet.bump_readies, "started")
        self.assertEqual(Outlet._meta.get_field("bump_readies").default, "started")

    def test_a_ticket_nobody_started_is_refused_in_words_and_nothing_moves(self):
        answer = self.bump_answer()
        self.assertEqual(answer.status_code, 409)
        self.assertEqual(answer.json()["error"], "Nothing on this ticket is started yet. Tap Start Prep on a dish first.")
        self.assertEqual(self.status(), "sent")
        self.assertFalse(KitchenMessage.objects.filter(order=self.order).exists())

    def test_only_the_dishes_being_made_become_ready(self):
        cooking = self.second_dish("preparing")
        self.assertEqual(self.bump(), {"success": True, "bumped": 1, "not_started": 1})
        cooking.refresh_from_db()
        self.assertEqual((cooking.status, self.status()), ("ready", "sent"))
        self.assertEqual(KitchenMessage.objects.filter(order=self.order).count(), 1)

    def test_a_ticket_already_done_is_no_refusal(self):
        # Another screen got there first: nothing left, nothing to refuse.
        self.at("ready")
        self.assertEqual(self.bump(), {"success": True, "bumped": 0, "not_started": 0})

    def test_the_kitchen_screen_is_told_with_every_poll(self):
        url = reverse("kitchen-data")
        self.assertEqual(self.chef_client.get(url).json()["bump"], "started")
        self.outlet.bump_readies = "all"
        self.outlet.save(update_fields=["bump_readies"])
        self.assertEqual(self.chef_client.get(url).json()["bump"], "all")


class RefusedInKitchenWordsTest(_Cooking):
    def refusal(self, status, url_name, user=None):
        self.at(status)
        client = self._login(user) if user else self.chef_client
        resp = client.post(reverse(url_name, args=[self.order_item.id]))
        self.assertEqual(resp.status_code, 400, resp.content)
        return resp.json()["error"]

    def test_a_cancelled_dish(self):
        for url_name in ("item-start", "mark-ready"):
            with self.subTest(url_name):
                self.assertEqual(self.refusal("voided", url_name), "Burger was cancelled: there is nothing to do for it.")
        self.assertEqual(self.status(), "voided")

    def test_a_dish_not_sent_to_the_kitchen_yet(self):
        for status in ("pending", "review"):
            with self.subTest(status):
                self.assertEqual(self.refusal(status, "mark-ready"), "Burger has not been sent to the kitchen yet.")

    def test_ready_before_it_was_started(self):
        self.assertEqual(self.refusal("sent", "mark-ready"), "Tap Start Prep on Burger first.")
        self.assertEqual(self.status(), "sent")

    def test_serving_a_dish_still_being_made(self):
        self.assertEqual(self.refusal("preparing", "serve-item", user=self.waiter), "Burger is not ready yet.")
        self.assertEqual(self.status(), "preparing")

    def test_no_refusal_reads_like_code(self):
        words = [
            self.refusal("voided", "mark-ready"), self.refusal("pending", "item-start"),
            self.refusal("sent", "mark-ready"), self.refusal("sent", "serve-item", user=self.waiter),
        ]
        for said in words:
            self.assertNotIn("constraint", said)
            self.assertNotIn("'", said, "no status names in quotes")
