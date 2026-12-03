"""
The billing screen fits the window: the cart's total, Dispatch, Bill and
Clear are always on screen, and Clear asks before it empties the order.

Why (2 Dec 2026, two outside reviews of the demo, then measured): on a 1080p
laptop (Chrome leaves about 1920 x 960 for the page) Dispatch sat at 901 to
955 px and Bill and Clear at 963 to 1011 px, below the window. The workspace
was sized as the window minus a guessed 65 px header; the real header is
about 101 px (more with a banner above it). And Clear, beside Bill, threw
the whole order away in one tap.

Run: python manage.py test orders.tests.test_billing_fits_the_window
"""
from orders.tests.test_billing_browser import ADD_DISH, BillingBrowserBase

# Where the cart's foot is, and whether a tap at each button's middle lands on it.
FOOT = """
const inWindow = (sel) => {
  const el = document.querySelector(sel);
  if (!el) return "missing";
  const r = el.getBoundingClientRect();
  const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  return r.top >= 0 && r.bottom <= window.innerHeight && (hit === el || el.contains(hit)) ? "on screen" : `at ${Math.round(r.top)}-${Math.round(r.bottom)} of ${window.innerHeight}`;
};
return {
  total: inWindow(".context-sidebar .summary-total"),
  dispatch: inWindow('.context-sidebar [data-action="order.submit"]'),
  bill: inWindow('.context-sidebar [data-action="order.bill"]'),
  clear: inWindow('.context-sidebar [data-action="cart.clear"]'),
  page_scrolls: document.documentElement.scrollHeight > window.innerHeight + 1,
};
"""
ON_SCREEN = {"total": "on screen", "dispatch": "on screen", "bill": "on screen", "clear": "on screen", "page_scrolls": False}


class TheCartFitsTheWindowTest(BillingBrowserBase):

    def look(self, width, height, dishes):
        adds = "".join(f"await addDish({self.curd.id if i % 2 else self.paneer.id});" for i in range(dishes))
        seen = self.browse([("foot", ADD_DISH + adds + FOOT)], url=f"/billing/?table={self.table.id}",
                           viewport={"width": width, "height": height})
        return seen["foot"]

    def test_a_1080p_laptop(self):
        self.assertEqual(self.look(1920, 960, 1), ON_SCREEN)

    def test_a_full_cart_on_the_smallest_screens_the_desktop_layout_gets(self):
        for width, height in ((1366, 657), (1024, 700)):
            with self.subTest(size=f"{width}x{height}"):
                self.assertEqual(self.look(width, height, 12), ON_SCREEN)


class ClearAsksFirstTest(BillingBrowserBase):

    def test_no_keeps_the_order_and_yes_clears_it(self):
        seen = self.browse([
            ("ask", ADD_DISH + f"""
                await addDish({self.paneer.id}); await addDish({self.paneer.id});
                t.click('.context-sidebar [data-action="cart.clear"]');
                return await t.until(() => {{ const el = document.querySelector(".swal2-title"); return el && el.textContent; }});
            """),
            ("no", """
                t.click(".swal2-cancel");
                await t.until(() => !document.querySelector(".swal2-container"));
                return document.querySelectorAll("#cartItemsContainerDesktop .cart-row").length;
            """),
            ("yes", """
                t.click('.context-sidebar [data-action="cart.clear"]');
                await t.until(() => document.querySelector(".swal2-confirm"));
                t.click(".swal2-confirm");
                await t.until(() => !document.querySelector(".swal2-container"));
                return document.querySelectorAll("#cartItemsContainerDesktop .cart-row").length;
            """),
        ], url=f"/billing/?table={self.table.id}", viewport={"width": 1400, "height": 900})
        self.assertEqual(seen, {"ask": "Clear this order?", "no": 1, "yes": 0})
