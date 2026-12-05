"""
A pub's night on a phone, walked in a real browser and kept as a test: a
dish with options, a note and Pack as Takeaway; the cart and Dispatch; the
Active tab; Bill; the Bill and Pay screen (split, cash, then UPI, paid);
back to the floor. Then the kitchen screen on a tablet, upright and on its
side. At 320 x 622, 360 x 740 and 390 x 844.

At each screen: every control a tap can reach is on the screen and not
covered (a tap at its centre lands on it), nothing is wider than the
screen, and the browser reports no error.

Why (4 Dec 2026, item 8 of md_files/rasova_mobile_fix_plan_2026-12-04.md):
an outside review walked the phone order screen and listed what it never
saw: the Bill and Pay screen above all, where a mistake costs money. The
screens were each checked on their own; nothing walked one order through
all of them on a phone.

Run: python manage.py test orders.tests.test_phone_walk
"""
import json
from decimal import Decimal as D

from django.test import Client
from django.urls import reverse

from menu.models import MenuCategory, MenuItem, MenuItemModifierGroup, Modifier, ModifierGroup
from orders.models import Order, OrderItem, Payment
from orders.tests.test_billing_browser import BillingBrowserBase
from setup.models import PaymentConfig
from shifts.models import CashSession

PHONES = ((320, 622), (360, 740), (390, 844))

# What is wrong with the screen as it stands, in words: each control a tap
# can reach (scrolled to, as a thumb would) must be inside the screen's
# width and be what a tap at its centre lands on. tap() presses only such a
# control, where a thumb would: a script's click reaches a hidden button too.
SCREEN = r"""
const visible = (el) => el.getClientRects().length && getComputedStyle(el).visibility !== "hidden";
const nameOf = (el) => (el.getAttribute("aria-label") || el.textContent || el.id || el.className || el.tagName)
  .replace(/\s+/g, " ").trim().slice(0, 40);

/* "" when a thumb can press the element, else why not; and where it lands. */
function reach(el) {
  el.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
  const r = el.getBoundingClientRect();
  if (r.left < -1 || r.right > innerWidth + 1) {
    return { why: `${nameOf(el)}: off the side, ${Math.round(r.left)} to ${Math.round(r.right)}` };
  }
  const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  const label = hit && hit.closest("label");
  if (!hit || !(hit === el || el.contains(hit) || (label && label.control === el))) {
    return { why: `${nameOf(el)}: a tap lands on ${hit ? (hit.id ? "#" + hit.id : hit.className || hit.tagName) : "nothing"}` };
  }
  return { why: "", hit };
}

function problems(scope) {
  const out = [];
  const page = document.documentElement.scrollWidth;
  if (page > innerWidth + 1) out.push(`the page is ${page} px wide on a ${innerWidth} px screen`);
  const root = document.querySelector(scope);
  if (!root) return [`nothing matches ${scope}`];
  const controls = [...root.querySelectorAll('button, a[href], input:not([type="hidden"]), select, textarea, [data-action]')]
    .filter(visible);
  for (const el of controls) {
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) continue;
    const { why } = reach(el);
    if (why) out.push(why);
  }
  scrollTo(0, 0);
  return out;
}

function tap(selector) {
  const el = [...document.querySelectorAll(selector)].find(visible);
  if (!el) throw new Error(`nothing on the screen matches ${selector}`);
  const { why, hit } = reach(el);
  if (why) throw new Error(why);
  hit.click();
}
"""
SETTLE = "await new Promise((r) => setTimeout(r, 450));"


class PubWalkBase(BillingBrowserBase):

    def setUp(self):
        super().setUp()
        self.tenant.tenant_type = "pub"
        self.tenant.save()
        config = PaymentConfig.objects.get(outlet=self.outlet)
        config.upi_enabled = True
        config.upi_id = "pub@okhdfcbank"
        config.save()
        CashSession.objects.create(tenant=self.tenant, outlet=self.outlet, opened_by=self.owner,
                                   opening_balance=D("500"))
        food = MenuCategory.objects.get(tenant=self.tenant, name="Food")
        self.fries = MenuItem.objects.create(tenant=self.tenant, outlet=self.outlet, category=food,
                                             name="Peri Peri Fries", price=D("180"), gst_percentage=D("5"))
        size = ModifierGroup.objects.create(tenant=self.tenant, outlet=self.outlet, name="Size",
                                            is_required=True, max_select=1)
        Modifier.objects.create(group=size, name="Regular", price=D("0"))
        self.large = Modifier.objects.create(group=size, name="Large", price=D("60"))
        MenuItemModifierGroup.objects.create(menu_item=self.fries, modifier_group=size)
        for n in range(8):
            MenuItem.objects.create(tenant=self.tenant, outlet=self.outlet, category=food,
                                    name=f"Chicken Wings {n}", price=D("320"), gst_percentage=D("5"))


class PhoneWalkTest(PubWalkBase):

    def walk(self, width, height):
        phone = {"width": width, "height": height, "mobile": True}
        return self.browse([
            ("menu", SCREEN + 'return problems(".menu-area");'),
            ("sheet", SCREEN + f"""
                tap('[data-action="menu.pick"][data-id="{self.fries.id}"]');
                await t.until(() => document.querySelector("#itemModal.show .modifier-check"));
                {SETTLE}
                const seen = problems("#itemModal .modal-content");
                tap("#mod_{self.large.id}");
                tap("#itemNote");
                document.getElementById("itemNote").value = "extra crispy";
                tap('label[for="itemTakeaway"]');
                tap('[data-action="menu.add"]');
                await t.until(() => !document.querySelector("#itemModal.show") && !document.querySelector(".modal-backdrop"));
                tap('.menu-card[data-id="{self.curd.id}"] [data-action="menu.quick"]');
                return seen;
            """),
            ("cart", SCREEN + """
                tap(".fab-cart");
                await t.until(() => document.getElementById("mobileCartPage").classList.contains("show"));
            """ + SETTLE + """
                return { problems: problems("#mobileCartPage"),
                         rows: t.all("#cartItemsContainerMobile .cart-row").map((r) => r.textContent.replace(/\\s+/g, " ").trim()) };
            """),
            ("dispatch", SCREEN + """
                tap('#cartSummaryBlockMobile [data-action="order.submit"]');
                await t.until(() => !document.getElementById("mobileCartPage").classList.contains("show"));
                await t.until(() => document.querySelector('#runningItemsMobile [data-action="order.cancel"]'));
            """ + SETTLE + """                                    // the cart page slides away
                tap(".fab-cart");
                await t.until(() => document.getElementById("mobileCartPage").classList.contains("show"));
            """ + SETTLE + """                                    // and back in
                tap("#tabRunningMobile");
            """ + SETTLE + """
                return { problems: problems("#mobileCartPage"), active: t.text("#runningItemsMobile").replace(/\\s+/g, " ").slice(0, 160) };
            """),
            # The Active tab lists what was sent; Bill is on the Order tab's foot.
            ("bill", SCREEN + """
                tap("#tabCartMobile");
            """ + SETTLE + """
                tap('#cartSummaryBlockMobile [data-action="order.bill"]');
                return true;
            """, "/bill/"),
            ("bill_page", SCREEN + 'return problems(".bill-page");'),
            ("split", SCREEN + """
                tap('[data-action="pay.split"]');
                await t.until(() => document.querySelector(".swal2-popup #split-people"));
            """ + SETTLE + """
                const seen = problems(".swal2-popup");
                tap(".swal2-confirm");
                await t.until(() => !document.querySelector(".swal2-container"));
                return { problems: seen, amount: document.getElementById("payAmount").value };
            """),
            ("cash", SCREEN + """
                tap('[data-action="pay.method"][data-method="cash"]');
                return true;
            """, {"selector": ".payments"}),
            ("part_paid", SCREEN + """
                return { problems: problems(".bill-page"), balance: t.text(".balance-val"), amount: document.getElementById("payAmount").value };
            """),
            ("upi", SCREEN + """
                tap('[data-action="pay.method"][data-method="upi"]');
                // A notice that closes by itself; the page then reloads paid.
                await t.until(() => document.querySelector(".swal2-popup .swal2-title"));
                return t.text(".swal2-popup .swal2-title");
            """, {"selector": ".paid-note"}),
            ("paid", SCREEN + """
                return { problems: problems(".bill-page"), note: t.text(".paid-note"), balance: t.text(".balance-val") };
            """),
            ("floor", SCREEN + """
                tap(".nav-back");
                return location.pathname;
            """, "/tables/"),
            ("tables", SCREEN + 'return { problems: problems("body"), path: location.pathname };'),
            # This pub has no network printer: the server refuses to print
            # the settled bill itself, and the page opens the receipt instead.
        ], url=f"/billing/?table={self.table.id}", viewport=phone, allow=("/print-bill/",))

    def test_a_pub_night_on_each_phone(self):
        for width, height in PHONES:
            with self.subTest(phone=f"{width}x{height}"):
                # Each phone starts on a clear floor, even when the phone
                # before it failed half way (5 Dec 2026: one failure in CI
                # left its order, and the next phone found two).
                Payment.objects.all().delete()
                Order.objects.all().delete()
                self.table.state = "free"
                self.table.save()
                seen = self.walk(width, height)
                screens = {step: (result if isinstance(result, list) else result["problems"])
                           for step, result in seen.items() if isinstance(result, (list, dict))}
                self.assertEqual(screens, {step: [] for step in screens}, "a control out of reach")
                self.assertEqual(seen["cart"]["rows"], ["Peri Peri FriesTakeaway Large extra crispy 1 ₹240",
                                                        "Curd 1 ₹30"])
                self.assertEqual(seen["dispatch"]["active"],
                                 "1 × Peri Peri FriesParcel sent + Large 1 × Curd sent Cancel Entire Order")
                # 240 + 30, GST 12 on the fries, a packed dish's parcel charge
                # 10 + 1.80 GST: 293.80, rounded to 294, split in two
                self.assertEqual(seen["split"]["amount"], "147.00")
                self.assertEqual((seen["part_paid"]["balance"], seen["part_paid"]["amount"]), ("₹147.00", "147.00"))
                self.assertEqual(seen["upi"], "Payment complete, order closed")
                self.assertEqual((seen["paid"]["note"], seen["paid"]["balance"]), ("PAYMENT COMPLETE", "FULLY PAID"))
                self.assertEqual(seen["tables"]["path"], "/tables/")
                order = Order.objects.get(tenant=self.tenant)
                self.assertEqual(order.status, "closed")
                self.assertEqual(sorted(order.payments.values_list("method", "amount")),
                                 [("cash", D("147.00")), ("upi", D("147.00"))])


class KitchenTabletWalkTest(PubWalkBase):
    """The kitchen screen on a tablet, upright and on its side, with a
    ticket on it: Start Prep, Ready, Bump."""

    def send_an_order(self):
        client = Client()
        client.force_login(self.owner)
        made = client.post(reverse("create-order"), data=json.dumps({
            "table_id": self.table.id, "source": "dine_in",
            "cart": [{"id": self.fries.id, "quantity": 2, "modifiers": [self.large.id], "note": "extra crispy"},
                     {"id": self.curd.id, "quantity": 1}],
        }), content_type="application/json").json()
        sent = client.post(reverse("send-to-kitchen", args=[made["order_id"]]))
        self.assertEqual(sent.status_code, 200)

    def walk(self, width, height):
        self.send_an_order()
        return self.browse([
            ("board", SCREEN + """
                await t.until(() => document.querySelector('[data-action="item.start"]'));
            """ + SETTLE + 'return problems("body");'),
            ("started", SCREEN + """
                tap('[data-action="item.start"]');
                await t.until(() => document.querySelector('[data-action="item.ready"]'));
            """ + SETTLE + 'return problems("body");'),
            ("bumped", SCREEN + """
                const before = t.all('[data-action="kot.bump"]').length;
                tap('[data-action="kot.bump"]');
                await t.until(() => !document.querySelector('[data-action="kot.bump"]'));
                return { before, after: t.all('[data-action="kot.bump"]').length,
                         board: document.body.innerText.replace(/\\s+/g, " ").slice(0, 400) };
            """),
        ], url="/kitchen/", viewport={"width": width, "height": height})

    def test_the_kitchen_on_a_tablet_both_ways_up(self):
        for width, height in ((768, 1024), (1024, 768)):
            with self.subTest(tablet=f"{width}x{height}"):
                seen = self.walk(width, height)
                self.assertEqual((seen["board"], seen["started"]), ([], []), "a control out of reach")
                # The outlet's Bump takes only what was started (its default):
                # the fries are done, the curd stays on the ticket to start.
                self.assertEqual((seen["bumped"]["before"], seen["bumped"]["after"]), (1, 0))
                self.assertIn("1 Curd START PREP", seen["bumped"]["board"])
                self.assertEqual(sorted(OrderItem.objects.values_list("menu_item__name", "status")),
                                 [("Curd", "sent"), ("Peri Peri Fries", "ready")])
                Order.objects.all().delete()
