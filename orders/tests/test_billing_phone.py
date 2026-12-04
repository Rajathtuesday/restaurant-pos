"""
The order screens on a phone: the cart's foot, the dish list, the floating
bar, the dish sheet and the + on a card, at 320 x 622, 360 x 740 and
390 x 844 (a phone browser, touch on).

Why (4 Dec 2026, an outside review of the phone order flow, measured on the
live demo and here; md_files/rasova_mobile_fix_plan_2026-12-04.md):
  * Bill and Clear were the last thing in the dine-in cart's scrolling list,
    under the pinned Total and Dispatch: hidden at 320 x 622 with one dish,
    and on every phone from about four dishes. The token counter's pinned
    foot carried the whole breakdown, 315 px of a 622 px screen, and left
    the dishes 185 px. The counter (pay and print at once) had no Clear.
  * One dish fitted on a 320 x 622 screen, the first starting 401 px down.
  * The floating bar said "View Order (₹0)" with an empty cart.
  * The sheet said "No modifiers available." on every plain dish; the "Pack
    as Takeaway" row was 19 px tall; a required option could be skipped. It
    asked the server for a dish's options on every tap, so offline a dish
    never opened before showed none and went without its size.
  * Every dish took two taps (the + is the owner's lift of 4 Dec 2026).

Run: python manage.py test orders.tests.test_billing_phone
"""
from decimal import Decimal as D

from django.utils import timezone

from core.utils import get_business_date
from menu.models import MenuCategory, MenuItem, MenuItemModifierGroup, Modifier, ModifierGroup
from orders.models import Order
from orders.tests.test_billing_browser import ADD_DISH, BillingBrowserBase
from tenants.models import TenantFeatureOverride
from tokens.models import TokenOrder

PHONES = ((320, 622), (360, 740), (390, 844))

# Is the element on the screen and what a tap at its middle hits?
ON_SCREEN = """
const onScreen = (sel) => {
  const el = typeof sel === "string" ? [...document.querySelectorAll(sel)].find((e) => e.getClientRects().length) : sel;
  if (!el) return "missing";
  const r = el.getBoundingClientRect();
  const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  return r.top >= 0 && r.bottom <= innerHeight && (hit === el || el.contains(hit))
    ? "on screen" : `at ${Math.round(r.top)}-${Math.round(r.bottom)} of ${innerHeight}`;
};
"""


class PhoneBase(BillingBrowserBase):
    def setUp(self):
        super().setUp()
        food = MenuCategory.objects.get(tenant=self.tenant, name="Food")
        self.dishes = [MenuItem.objects.create(tenant=self.tenant, outlet=self.outlet, category=food,
                                               name=f"Veg Spring Rolls {n}", price=D("100"), gst_percentage=D("5"))
                       for n in range(10)]

    def phone(self, width, height):
        return {"width": width, "height": height, "mobile": True}

    def token_order(self):
        order = Order.objects.create(tenant=self.tenant, outlet=self.outlet, created_by=self.owner,
                                     source="counter", status="open")
        TokenOrder.objects.create(tenant=self.tenant, outlet=self.outlet, order=order, token_number=1,
                                  date=get_business_date(timezone.now(), self.outlet))
        return order


class TheCartFootTest(PhoneBase):
    """The phone cart's foot is pinned and holds what finishes an order: the
    total, the main button and the small actions, on screen whatever the
    phone and however many dishes; the foot stays slim."""

    def dine_in(self, width, height, dishes):
        adds = "".join(f"await addDish({self.dishes[i].id});" for i in range(dishes))
        return self.browse([("foot", ADD_DISH + ON_SCREEN + adds + """
            t.click(".fab-cart");
            await t.until(() => document.getElementById("mobileCartPage").classList.contains("show"));
            await new Promise((r) => setTimeout(r, 400));          // the page slides in
            const page = document.getElementById("mobileCartPage");
            return {
              main: onScreen('#cartSummaryBlockMobile [data-action="order.submit"]'),
              bill: page.querySelector('[data-action="order.bill"]') ? onScreen('#mobileCartPage [data-action="order.bill"]') : "none",
              clear: onScreen('#mobileCartPage [data-action="cart.clear"]'),
              foot: Math.round(document.getElementById("cartSummaryBlockMobile").getBoundingClientRect().height),
            };
        """)], url=f"/billing/?table={self.table.id}", viewport=self.phone(width, height))["foot"]

    def test_dine_in_bill_and_clear_are_always_on_screen(self):
        for width, height in PHONES:
            for dishes in (1, 8):
                with self.subTest(phone=f"{width}x{height}", dishes=dishes):
                    seen = self.dine_in(width, height, dishes)
                    self.assertEqual({k: seen[k] for k in ("main", "bill", "clear")},
                                     {"main": "on screen", "bill": "on screen", "clear": "on screen"})
                    self.assertLessEqual(seen["foot"], 176)

    def test_the_dishes_still_scroll_to_the_last_one(self):
        adds = "".join(f"await addDish({self.dishes[i].id});" for i in range(8))
        seen = self.browse([("last", ADD_DISH + ON_SCREEN + adds + """
            t.click(".fab-cart");
            await t.until(() => document.getElementById("mobileCartPage").classList.contains("show"));
            await new Promise((r) => setTimeout(r, 400));
            const body = document.querySelector("#mobileCartPage .mobile-cart-page-body");
            body.scrollTop = body.scrollHeight;                  // to the end of the list
            await new Promise((r) => setTimeout(r, 100));
            const end = [...document.querySelectorAll("#cartViewMobile .cart-page-breakdown > *")]
              .filter((e) => e.getClientRects().length).pop();
            const atEnd = onScreen(end);
            const last = document.querySelector("#cartItemsContainerMobile .cart-row:last-child");
            last.scrollIntoView({ block: "nearest" });
            await new Promise((r) => setTimeout(r, 100));
            return { end: atEnd, last: onScreen(last) };
        """)], url=f"/billing/?table={self.table.id}", viewport=self.phone(320, 622))
        self.assertEqual(seen["last"], {"end": "on screen", "last": "on screen"})


class TheCounterFootTest(PhoneBase):
    kitchen_display = False         # pay and print the slip in one go

    def test_the_counter_has_a_clear_on_a_phone_and_a_laptop(self):
        """It had none: a wrong cart came off one dish at a time."""
        adds = "".join(f"await addDish({self.dishes[i].id});" for i in range(8))
        phone = self.browse([("foot", ADD_DISH + ON_SCREEN + adds + """
            t.click(".fab-cart");
            await t.until(() => document.getElementById("mobileCartPage").classList.contains("show"));
            await new Promise((r) => setTimeout(r, 400));
            return { pay: onScreen('#cartSummaryBlockMobile [data-action="order.submit"]'),
                     clear: onScreen('#cartSummaryBlockMobile [data-action="cart.clear"]'),
                     bill: !!document.querySelector('[data-action="order.bill"]') };
        """)], viewport=self.phone(320, 622))
        self.assertEqual(phone["foot"], {"pay": "on screen", "clear": "on screen", "bill": False})
        laptop = self.browse([("clear", ADD_DISH + f"""
            await addDish({self.dishes[0].id});
            t.click('.context-sidebar [data-action="cart.clear"]');
            await t.until(() => document.querySelector(".swal2-confirm"));
            t.click(".swal2-confirm");
            await t.until(() => !document.querySelector(".swal2-container"));
            return t.text("#cartItemsContainerDesktop");
        """)], viewport={"width": 1400, "height": 900})
        self.assertEqual(laptop["clear"], "Empty Order")


class TheTokenFootTest(PhoneBase):

    def test_the_token_counter_foot_leaves_the_dishes_the_screen(self):
        for width, height in PHONES:
            with self.subTest(phone=f"{width}x{height}"):
                order = self.token_order()
                taps = "".join(f"t.click('.menu-card[data-id=\"{self.dishes[i].id}\"]');" for i in range(8))
                seen = self.browse([("foot", ON_SCREEN + taps + """
                    t.click("#fabCart");
                    await t.until(() => document.querySelector("#mobileCartOffcanvas.show"));
                    await new Promise((r) => setTimeout(r, 500));
                    return { checkout: onScreen('#cartSummaryBlockMobile [data-action="order.submit"]'),
                             clear: onScreen('#cartSummaryBlockMobile [data-action="cart.clear"]'),
                             foot: Math.round(document.getElementById("cartSummaryBlockMobile").getBoundingClientRect().height),
                             subtotalScrolls: !!document.querySelector("#cartViewMobile .view-subtotal") };
                """)], url=f"/token/{order.id}/bill/", viewport=self.phone(width, height))["foot"]
                self.assertEqual((seen["checkout"], seen["clear"], seen["subtotalScrolls"]), ("on screen", "on screen", True))
                self.assertLessEqual(seen["foot"], 176)
                TokenOrder.objects.all().delete()
                Order.objects.all().delete()


class ThePhoneMenuTest(PhoneBase):
    """Dishes fully on screen above the floating bar, as the page opens."""

    COUNT = """
        const fab = document.querySelector(".fab-cart").getBoundingClientRect().top;
        return [...document.querySelectorAll(".menu-card")].filter((c) => {
          const r = c.getBoundingClientRect();
          return r.height > 0 && r.top >= 0 && r.bottom <= fab;
        }).length;
    """

    def test_more_dishes_fit_a_phone(self):
        for (width, height), least in zip(PHONES, (4, 6, 8)):
            with self.subTest(phone=f"{width}x{height}"):
                seen = self.browse([("count", self.COUNT)], url=f"/billing/?table={self.table.id}",
                                   viewport=self.phone(width, height))
                self.assertGreaterEqual(seen["count"], least)

    def test_a_long_name_stays_inside_its_card(self):
        self.dishes[0].name = "Chicken Tikka Masala With Butter Naan Combo"
        self.dishes[0].save()
        seen = self.browse([("fits", f"""
            const card = document.querySelector('.menu-card[data-id="{self.dishes[0].id}"]');
            const name = card.querySelector(".item-name");
            return {{ inside: name.getBoundingClientRect().right <= card.getBoundingClientRect().right + 0.5,
                      page: document.documentElement.scrollWidth <= innerWidth }};
        """)], viewport=self.phone(320, 622))
        self.assertEqual(seen["fits"], {"inside": True, "page": True})


# A phone held sideways, as its browser leaves it: 780 x 250 is the owner's
# screenshot of 4 Dec 2026 (Brave, address bar and toolbar showing).
SIDEWAYS = ((780, 250), (667, 320), (915, 370))

# Scroll as a thumb does, whichever box scrolls: a dish's top just under
# whatever stays pinned at the top. Then a dish is seen when both of its
# corners are its own (not under the header or the floating bar).
THUMB = """
const scroller = (el) => {
  for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
    const s = getComputedStyle(p).overflowY;
    if ((s === "auto" || s === "scroll") && p.scrollHeight > p.clientHeight) return p;
  }
  return null;
};
const pinnedBottom = () => Math.max(0, document.querySelector(".pos-header").getBoundingClientRect().bottom);
const bringUp = async (el) => {
  for (let i = 0; i < 3; i++) {
    const box = scroller(el);
    if (box) window.scrollTo({ top: document.documentElement.scrollHeight, behavior: "instant" });
    const gap = el.getBoundingClientRect().top - pinnedBottom();
    if (box) box.scrollTop += gap; else window.scrollBy({ top: gap, behavior: "instant" });
    await new Promise((r) => setTimeout(r, 50));
  }
};
const seenWhole = (el) => {
  const r = el.getBoundingClientRect();
  if (!r.height) return false;
  const a = document.elementFromPoint(r.left + 4, r.top + 4), b = document.elementFromPoint(r.right - 4, r.bottom - 4);
  return !!a && !!b && el.contains(a) && el.contains(b);
};
"""


class TheSidewaysPhoneTest(PhoneBase):
    """A phone held sideways is about 250 px high. The header stayed pinned at
    96 px and the floating bar took 75 px, leaving a 79 px strip for 93 px
    dishes: one dish at a time, and none whole in the owner's screenshot."""

    def test_dishes_fill_a_phone_held_sideways(self):
        for width, height in SIDEWAYS:
            with self.subTest(phone=f"{width}x{height}"):
                seen = self.browse([("count", THUMB + """
                    const cards = [...document.querySelectorAll(".menu-card")];
                    await bringUp(cards[4]);
                    return cards.filter(seenWhole).length;
                """)], url=f"/billing/?table={self.table.id}", viewport=self.phone(width, height))
                self.assertGreaterEqual(seen["count"], 4)


# The cart held sideways: what share of the screen is left to the dishes, is
# the first dish seen whole, and are the buttons that finish the order on it.
CART_ROOM = """
const room = (pageSel, listSel, footSel) => {
  const list = document.querySelector(listSel).getBoundingClientRect();
  const first = document.querySelector(`${pageSel} .cart-row`);
  const r = first ? first.getBoundingClientRect() : null;
  return {
    list: Math.round(Math.min(list.bottom, innerHeight) - Math.max(list.top, 0)),
    share: Math.round(100 * (Math.min(list.bottom, innerHeight) - Math.max(list.top, 0)) / innerHeight),
    first: r && r.top >= list.top - 1 && r.bottom <= list.bottom + 1 ? "whole" : (r ? `at ${Math.round(r.top)}-${Math.round(r.bottom)} in ${Math.round(list.top)}-${Math.round(list.bottom)}` : "missing"),
    foot: Math.round(document.querySelector(footSel).getBoundingClientRect().height),
  };
};
"""


class TheSidewaysCartTest(PhoneBase):
    """Held sideways (about 250 to 370 px high), the cart page's title, its
    Order and Active tabs and its foot filled the screen: the owner's 851 x
    362 screenshot showed Total, Dispatch, Bill and Clear and no dish at
    all. The dishes keep at least 40 percent of the screen, the first one is
    seen whole, and Dispatch, Bill and Clear stay on screen."""

    def test_the_dine_in_cart_shows_its_dishes_held_sideways(self):
        adds = "".join(f"await addDish({self.dishes[i].id});" for i in range(3))
        for width, height in SIDEWAYS + ((851, 362),):
            with self.subTest(phone=f"{width}x{height}"):
                seen = self.browse([("cart", ADD_DISH + ON_SCREEN + CART_ROOM + adds + """
                    t.click(".fab-cart");
                    await t.until(() => document.getElementById("mobileCartPage").classList.contains("show"));
                    await new Promise((r) => setTimeout(r, 400));
                    return { ...room("#mobileCartPage", "#mobileCartPage .mobile-cart-page-body", "#cartSummaryBlockMobile"),
                             main: onScreen('#cartSummaryBlockMobile [data-action="order.submit"]'),
                             bill: onScreen('#cartSummaryBlockMobile [data-action="order.bill"]'),
                             clear: onScreen('#cartSummaryBlockMobile [data-action="cart.clear"]') };
                """)], url=f"/billing/?table={self.table.id}", viewport=self.phone(width, height))["cart"]
                self.assertEqual((seen["first"], seen["main"], seen["bill"], seen["clear"]),
                                 ("whole", "on screen", "on screen", "on screen"), seen)
                self.assertGreaterEqual(seen["share"], 40, seen)

    def test_the_token_cart_shows_its_dishes_held_sideways(self):
        for width, height in SIDEWAYS + ((851, 362),):
            with self.subTest(phone=f"{width}x{height}"):
                order = self.token_order()
                taps = "".join(f"t.click('.menu-card[data-id=\"{self.dishes[i].id}\"]');" for i in range(3))
                seen = self.browse([("cart", ON_SCREEN + CART_ROOM + taps + """
                    t.click("#fabCart");
                    await t.until(() => document.querySelector("#mobileCartOffcanvas.show"));
                    await new Promise((r) => setTimeout(r, 500));
                    return { ...room("#mobileCartOffcanvas", "#cartViewMobile", "#cartSummaryBlockMobile"),
                             main: onScreen('#cartSummaryBlockMobile [data-action="order.submit"]'),
                             clear: onScreen('#cartSummaryBlockMobile [data-action="cart.clear"]') };
                """)], url=f"/token/{order.id}/bill/", viewport=self.phone(width, height))["cart"]
                TokenOrder.objects.all().delete()      # before the checks, so a failing size
                Order.objects.all().delete()           # leaves the next one its token number
                self.assertEqual((seen["first"], seen["main"], seen["clear"]),
                                 ("whole", "on screen", "on screen"), seen)
                self.assertGreaterEqual(seen["share"], 40, seen)


class TheTokenDashboardTest(PhoneBase):
    """The token dashboard's six counts (Next Token, Counter Active, Online
    Active, Completed, Revenue, Cancelled) took six columns from 769 px wide,
    but a column cannot be narrower than its longest word: at 780 px (a phone
    held sideways) the cards needed 752 px of a 732 px row and the last one
    ran 20 px out of it, past the screen's edge with Linux's fonts (CI, 4 Dec
    2026). The cards stay inside their row at every width."""

    def test_the_counts_stay_inside_their_row(self):
        for width in (500, 640, 700, 769, 780, 820, 900, 1024, 1400):
            with self.subTest(width=width):
                seen = self.browse([("row", """
                    const row = document.querySelector(".stats-row").getBoundingClientRect();
                    return [...document.querySelectorAll(".stats-row .stat-card")]
                      .map((c) => c.getBoundingClientRect())
                      .filter((r) => r.left < row.left - 0.5 || r.right > row.right + 0.5)
                      .map((r) => `${Math.round(r.left)}..${Math.round(r.right)} in ${Math.round(row.left)}..${Math.round(row.right)}`);
                """)], url="/token/", viewport={"width": width, "height": 800})
                self.assertEqual(seen["row"], [])


class TheCategoryBarTest(PhoneBase):
    """Tapping a category on a phone shows its dishes. The bar scrolled the
    window, but the menu scrolled in a box of its own, one screen high: the
    window could move only the header's height, so a category further down
    never came up (from March 2026 to 4 Dec 2026)."""

    def setUp(self):
        super().setUp()
        food = MenuCategory.objects.get(tenant=self.tenant, name="Food")
        for n in range(8):
            MenuItem.objects.create(tenant=self.tenant, outlet=self.outlet, category=food,
                                    name=f"Gobi Manchurian {n}", price=D("150"), gst_percentage=D("5"))
        drinks = MenuCategory.objects.create(tenant=self.tenant, outlet=self.outlet, name="Drinks", display_order=5)
        for n in range(4):
            MenuItem.objects.create(tenant=self.tenant, outlet=self.outlet, category=drinks,
                                    name=f"Lime Soda {n}", price=D("60"), gst_percentage=D("5"))

    def test_the_category_bar_brings_up_a_category_further_down(self):
        for width, height in ((390, 844),) + SIDEWAYS[:1]:
            with self.subTest(phone=f"{width}x{height}"):
                seen = self.browse([("jump", """
                    const chip = [...document.querySelectorAll(".mobile-category-nav .category-item")]
                      .find((c) => c.textContent.trim() === "Drinks");
                    chip.click();
                    await new Promise((r) => setTimeout(r, 1500));      // a smooth scroll
                    const title = [...document.querySelectorAll("h3.menu-section-title")]
                      .find((h) => h.textContent.trim() === "Drinks");
                    const r = title.getBoundingClientRect();
                    const hit = document.elementFromPoint(r.left + 10, r.top + r.height / 2);
                    return { onScreen: r.top >= 0 && r.bottom <= innerHeight, uncovered: !!hit && title.contains(hit) };
                """)], url=f"/billing/?table={self.table.id}", viewport=self.phone(width, height))
                self.assertEqual(seen["jump"], {"onScreen": True, "uncovered": True})


class TheFloatingBarTest(PhoneBase):

    def test_it_says_what_is_in_the_cart_and_never_zero(self):
        seen = self.browse([
            ("empty", 'return t.text(".fab-cart");'),
            ("two", ADD_DISH + f"""
                await addDish({self.paneer.id}); await addDish({self.paneer.id}); await addDish({self.curd.id});
                return t.text(".fab-cart");
            """),
        ], viewport=self.phone(390, 844))
        # 2 x 200 at 5% and a curd: 450
        self.assertEqual(seen, {"empty": "View Order", "two": "View Order · 3 items · ₹450"})

    def test_the_token_counter_says_the_same(self):
        order = self.token_order()
        seen = self.browse([
            ("empty", 'return t.text("#fabCart");'),
            ("one", f"""t.click('.menu-card[data-id="{self.curd.id}"]'); return t.text("#fabCart");"""),
        ], url=f"/token/{order.id}/bill/", viewport=self.phone(390, 844))
        self.assertEqual(seen, {"empty": "View Order", "one": "View Order · 1 item · ₹30"})


class OptionsBase(PhoneBase):
    """A cafe whose owner switched dish options (modifiers) on, so it has the
    token counter too, and a dish whose size must be picked."""

    def setUp(self):
        super().setUp()
        TenantFeatureOverride.objects.create(tenant=self.tenant, feature="modifiers", enabled=True)
        food = MenuCategory.objects.get(tenant=self.tenant, name="Food")
        self.dosa = MenuItem.objects.create(tenant=self.tenant, outlet=self.outlet, category=food,
                                            name="Masala Dosa", price=D("120"), gst_percentage=D("5"))
        size = ModifierGroup.objects.create(tenant=self.tenant, outlet=self.outlet, name="Size",
                                            is_required=True, max_select=1)
        Modifier.objects.create(group=size, name="Small", price=D("0"))
        self.large = Modifier.objects.create(group=size, name="Large", price=D("40"))
        MenuItemModifierGroup.objects.create(menu_item=self.dosa, modifier_group=size)


class TheDishSheetTest(OptionsBase):

    def test_a_plain_dish_asks_nothing_and_says_nothing(self):
        seen = self.browse([("sheet", f"""
            t.click('[data-action="menu.pick"][data-id="{self.curd.id}"]');
            await t.until(() => document.querySelector("#itemModal.show"));
            const now = t.text("#modifierContainer");
            await new Promise((r) => setTimeout(r, 500));
            return {{ now, later: t.text("#modifierContainer"),
                      asked: performance.getEntriesByType("resource").some((e) => e.name.includes("/item-modifiers/")) }};
        """)], viewport=self.phone(390, 844))
        self.assertEqual(seen["sheet"], {"now": "", "later": "", "asked": False})

    def test_with_the_connection_down_a_dish_still_shows_its_size(self):
        """The page carries every dish's options: nothing to fetch on a tap."""
        seen = self.browse([("offline", f"""
            window.fetch = () => Promise.reject(new TypeError("Failed to fetch"));
            t.click('[data-action="menu.pick"][data-id="{self.dosa.id}"]');
            await t.until(() => document.querySelector("#itemModal.show"));
            await new Promise((r) => setTimeout(r, 400));
            const options = t.all("#modifierContainer .modifier-check").map((i) => i.value);
            document.getElementById("mod_{self.large.id}").click();
            t.click('[data-action="menu.add"]');
            await t.until(() => !document.querySelector("#itemModal.show") && !document.querySelector(".modal-backdrop"));
            return {{ options, picked: t.text("#cartItemsContainerMobile .cart-row .cart-item-note") }};
        """)], viewport=self.phone(390, 844))
        self.assertEqual(seen["offline"], {"options": ["Large", "Small"], "picked": "Large"})

    def test_the_takeaway_row_is_a_thumb_sized_target(self):
        seen = self.browse([("row", f"""
            t.click('[data-action="menu.pick"][data-id="{self.curd.id}"]');
            await t.until(() => document.querySelector("#itemModal.show"));
            await new Promise((r) => setTimeout(r, 400));
            const label = document.querySelector('label[for="itemTakeaway"]');
            const r = label.getBoundingClientRect();
            // a tap near the row's right end, far from the box
            document.elementFromPoint(r.right - 12, r.top + r.height / 2).click();
            return {{ height: Math.round(r.height), ticked: document.getElementById("itemTakeaway").checked }};
        """)], viewport=self.phone(320, 622))
        self.assertGreaterEqual(seen["row"]["height"], 44)
        self.assertTrue(seen["row"]["ticked"])

    def test_a_required_size_is_asked_for_inside_the_sheet(self):
        seen = self.browse([
            ("refused", f"""
                t.click('[data-action="menu.pick"][data-id="{self.dosa.id}"]');
                await t.until(() => document.querySelector("#itemModal.show .modifier-check"));
                t.click('[data-action="menu.add"]');
                await new Promise((r) => setTimeout(r, 300));
                return {{ open: !!document.querySelector("#itemModal.show"), says: t.text("#sheetProblem"),
                          rows: t.all("#cartItemsContainerMobile .cart-row").length }};
            """),
            ("added", f"""
                document.getElementById("mod_{self.large.id}").click();
                t.click('[data-action="menu.add"]');
                await t.until(() => !document.querySelector("#itemModal.show") && !document.querySelector(".modal-backdrop"));
                const row = document.querySelector("#cartItemsContainerMobile .cart-row");
                return {{ text: row.textContent.replace(/\\s+/g, " ").trim() }};
            """),
        ], viewport=self.phone(390, 844))
        self.assertEqual(seen["refused"], {"open": True, "says": 'Please choose an option for "Size".', "rows": 0})
        self.assertIn("Masala Dosa", seen["added"]["text"])
        self.assertIn("Large", seen["added"]["text"])
        self.assertIn("₹160", seen["added"]["text"])

    def test_the_token_counter_opens_the_sheet_for_a_dish_with_options(self):
        """Its one tap added the dosa with no size."""
        order = self.token_order()
        seen = self.browse([
            ("dosa", f"""
                t.click('.menu-card[data-id="{self.dosa.id}"]');
                await t.until(() => document.querySelector("#itemModal.show .modifier-check"));
                await new Promise((r) => setTimeout(r, 400));   // Bootstrap ignores Cancel mid-slide
                return t.all("#cartItemsContainerDesktop .cart-row").length;
            """),
            ("plain", f"""
                document.querySelector("#itemModal .btn-quiet").click();
                await t.until(() => !document.querySelector("#itemModal.show") && !document.querySelector(".modal-backdrop"));
                t.click('.menu-card[data-id="{self.curd.id}"]');
                return {{ sheet: !!document.querySelector("#itemModal.show"),
                          rows: t.all("#cartItemsContainerDesktop .cart-row").length }};
            """),
        ], url=f"/token/{order.id}/bill/", viewport={"width": 1400, "height": 900})
        self.assertEqual(seen, {"dosa": 0, "plain": {"sheet": False, "rows": 1}})


class ThePlusTest(OptionsBase):

    def test_plus_adds_at_once_and_the_card_still_opens_the_sheet(self):
        seen = self.browse([
            ("plus", f"""
                const plus = '.menu-card[data-id="{self.curd.id}"] [data-action="menu.quick"]';
                t.click(plus); t.click(plus);
                return {{ sheet: !!document.querySelector("#itemModal.show"),
                          rows: t.all("#cartItemsContainerMobile .cart-row").map((r) => r.querySelector(".cart-item-name").textContent.trim()
                            + " x" + r.querySelector(".qty-value").textContent),
                          badge: t.text('.menu-card[data-id="{self.curd.id}"] .cart-badge') }};
            """),
            ("card", f"""
                t.click('.menu-card[data-id="{self.curd.id}"]');
                await t.until(() => document.querySelector("#itemModal.show"));
                return true;
            """),
            ("dosa", f"""
                return !!document.querySelector('.menu-card[data-id="{self.dosa.id}"] [data-action="menu.quick"]');
            """),
        ], viewport=self.phone(390, 844))
        self.assertEqual(seen["plus"], {"sheet": False, "rows": ["Curd x2"], "badge": "2"})
        self.assertTrue(seen["card"])
        self.assertFalse(seen["dosa"])           # a dish with options has no +: it always asks
