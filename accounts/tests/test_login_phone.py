"""
The sign-in page on a phone, upright and sideways, light and dark.

Why (4 Dec 2026, the owner's screenshot at rasova.net/login/ on a phone):
  * The dark welcome panel was meant to be hidden below 769 px, but the rule
    that hid it came before the panel's own "display: flex" in login.css, so
    the later rule won (since May 2026). On a phone the panel was squeezed
    into a strip above the form that cut "Finally running like it should"
    in half.
  * The theme switch sat over the corner of the form.
  * "POS Platform · Staff Access" broke before its last word, leaving
    "ACCESS" alone on a line.
  * The page was one screen high with nothing scrolling, so on a phone held
    sideways the form ran off the bottom and Sign In could not be reached.

Run: python manage.py test accounts.tests.test_login_phone
"""
from core.tests.browser import BrowserTestCase

PHONES = ((360, 640), (390, 844), (740, 340), (667, 320), (780, 250), (915, 370))
LAPTOP = (1280, 720)

LOOK = """
await new Promise((r) => setTimeout(r, 700));             // the form slides in
const shown = (e) => !!e && e.getClientRects().length > 0;
const box = (s) => document.querySelector(s).getBoundingClientRect();
const overlap = (a, b) => !(a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top);
const panel = document.querySelector(".left-panel");
const quote = box(".left-quote"), side = panel.getBoundingClientRect();

// Each line of the line under the logo holds more than one word.
const sub = document.querySelector(".rasova-sub"), lines = {};
const walk = document.createTreeWalker(sub, NodeFilter.SHOW_TEXT);
for (let n = walk.nextNode(); n; n = walk.nextNode()) {
  for (const m of n.data.matchAll(/\\S+/g)) {
    const r = document.createRange();
    r.setStart(n, m.index); r.setEnd(n, m.index + m[0].length);
    const top = Math.round(r.getBoundingClientRect().top);
    (lines[top] = lines[top] || []).push(m[0]);
  }
}
const alone = Object.values(lines).length > 1 ? Object.values(lines).filter((w) => w.length === 1).flat() : [];

const button = document.querySelector(".btn-login");
button.scrollIntoView({ block: "center", behavior: "instant" });
const b = button.getBoundingClientRect();
const hit = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2);
return {
  panel: shown(panel),
  quoteWhole: !shown(panel) || (quote.top >= side.top && quote.bottom <= side.bottom),
  switchOverForm: overlap(box(".theme-btn"), box(".auth-card")),
  wordAlone: alone,
  signIn: b.top >= 0 && b.bottom <= innerHeight && !!hit && button.contains(hit),
  sideways: document.documentElement.scrollWidth > innerWidth + 1,
  fillsScreen: box(".right-panel").height >= innerHeight - 1 && (!shown(panel) || side.height >= innerHeight - 1),
};
"""
DARK = """
document.querySelector(".theme-btn").click();
await new Promise((r) => setTimeout(r, 100));
if (!document.documentElement.classList.contains("dark")) throw new Error("the switch did not go dark");
window.scrollTo({ top: 0, behavior: "instant" });
""" + LOOK


class SignInOnAPhoneTest(BrowserTestCase):

    def look(self, width, height, mobile):
        out = self.run_page("/login/", [("light", LOOK), ("dark", DARK)],
                            viewport={"width": width, "height": height, "mobile": mobile})
        self.assertEqual(out["errors"], [])
        return out["results"]

    def test_a_phone_upright_or_sideways(self):
        for width, height in PHONES:
            with self.subTest(phone=f"{width}x{height}"):
                seen = self.look(width, height, mobile=True)
                want = {"panel": False, "quoteWhole": True, "switchOverForm": False, "wordAlone": [],
                        "signIn": True, "sideways": False, "fillsScreen": True}
                self.assertEqual(seen, {"light": want, "dark": want})

    def test_a_laptop_keeps_the_welcome_panel_whole(self):
        seen = self.look(*LAPTOP, mobile=False)
        want = {"panel": True, "quoteWhole": True, "switchOverForm": False, "wordAlone": [],
                "signIn": True, "sideways": False, "fillsScreen": True}
        self.assertEqual(seen, {"light": want, "dark": want})
