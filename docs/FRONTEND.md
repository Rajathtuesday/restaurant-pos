# The frontend: how a page's code is organised

From 12 November 2026 (phase 0 of the frontend plan). Read this before
adding a page or touching the billing screen.

## The rules, and the test that enforces each

| Rule | Enforced by |
|---|---|
| A template holds markup. Its JavaScript is a module in `static/js/`, its CSS a file in `static/css/`. | `core/tests/test_frontend_hygiene.py`: a baseline per template that can only shrink. |
| No `onclick=`. A button carries `data-action="cart.inc"`; the page's module handles it with one listener (`delegate()` in `core/dom.js`). | the same test |
| Server data reaches a script through one JSON block (`{{ data|json_script:"id" }}`), read with `pageData()` from `core/page_data.js`. Never a template tag inside a script. | the hygiene test counts inline script lines, so there is nowhere to put one |
| Nothing is loaded from a third-party host. Fonts, Bootstrap, icons, SweetAlert2 and Chart.js are in `static/vendor/` with their versions and hashes in `VENDOR.md`. | `test_frontend_hygiene` and `test_static_modules` |
| A page never reads a shared object (`apiClient`, `ui`, `offlineQueue`, `rasovaPlatform`, ...) while it is still parsing. They come from `core/app.js`, a module, which runs after the page is parsed. | the hygiene test's `globals` count |
| Modules import each other by static relative path only (`import { x } from "./y.js"`), no `import()` with a computed string, no `import.meta`. | `test_static_modules` checks every import after `collectstatic` |

## Where things are

```
static/js/core/      what base.html runs on every page
  app.js             builds everything below, wires the header, exports the shared objects
  http.js            createClient: JSON in and out, CSRF, the loading bar, errors as toasts, the manager-PIN retry
  offline.js         the order queue and the cash-payment queue (IndexedDB), replayed when the connection is back
  toast.js           createUi: toast, confirm, ask (one line of text: never prompt()), showLoading, hideLoading (wraps SweetAlert2)
  theme.js           dark and light
  notifications.js   the 8-second poll and the header badges
  live_feed.js       the one reader every live screen uses (kitchen, floor, an order, live orders, today's numbers, billing's Active panel):
                     an answer is shown when it was asked after what is on screen; poll() waits for a read on its
                     way, refresh() asks now, restart() drops older answers; signed out it stops
  signed_out.js      a 401 means signed out: shows base.html's notice once; every poller on the page then stops
  platform.js        where Rasova runs; the Android print bridge
  pwa.js             service worker registration, the install banner, the printing sheet
  checklist.js       the setup checklist in the corner
  request_id.js      a UUID per order request, so the server answers a replayed order with the first one (orders.OrderRequest)
  printing_status.js the printer chip's words, from the printing state in the 8-second notifications answer
  post_actions.js    a button or form that posts, then reloads or takes a row away: data-action="post",
                     data-url, data-confirm, data-ask, data-done, data-remove, data-then (no page script needed)
  page_actions.js    the shared buttons any page may have: page.print, page.reload, page.back, field.select;
                     on change: form.submit (a filter), range.pick (a report's period)
                     (app.js handles them; no page module may handle these names again: one tap would run twice)
  standalone.js      for a page without base.html (a printout): the shared buttons and nothing else
  theme_boot.js      for a page without base.html: dark mode before the first paint (a plain script in the head)
  money.js           rupees(): money written one way (core/money.py is the server's copy; one table of examples tests both).
                     Never build an amount by hand ("₹" + n, `Rs.${n}`): core/tests/test_money_one_way.py refuses it
  csrf.js, page_data.js, dom.js
static/js/tests/     node tests for the above (node --test "static/js/tests/*.test.mjs")
static/js/billing/   the billing screen: one module for the dine-in screen, the QSR counter and the token counter
  index.js           reads page-data, handles every data-action, wires the pieces below
  cart.js, parcel.js, dispatch.js, counter.js, running_order.js, menu.js, printing.js, tokens.js, ui.js, urls.js
static/js/bill/      the bill page: payment, discounts, printing, the Razorpay QR (phase 2's first page)
static/js/tables/    the floor plan: floor.js (the cards and sheets as markup), actions.js (what a tap asks the server; a refusal redraws the floor), loader.js (the 5-second refresh, through core/live_feed.js), index.js
static/js/kitchen/   the kitchen display: board.js (the tickets as markup), loader.js (the 5-second refresh, by station, through core/live_feed.js), actions.js (start, ready, bump, clear all), light.js (its own light switch), index.js; boot.js is a plain script in the head that sets light or dark before the first paint
static/js/running_order/ one order's dishes (/order/<id>/): view.js (the cards and who gets which button), loader.js (the 3-second refresh, through core/live_feed.js), actions.js (serve, remove one, cancel, comp, cancel the order; a second tap is ignored), index.js
static/js/dashboard/ the owner's dashboard: today.js (the minute's refresh of today's numbers), index.js (refresh, New Order, the Zomato and Swiggy switches)
static/js/qr_menu/   the guest QR menu (on public_base.html): cart.js, modifiers.js (a dish's options), order.js (placing it, a second round, the request id), status.js (the pill and sheet), view.js (what it draws, escaped), index.js; boot.js sets dark mode before the first paint
static/js/live_orders/ the live orders board: board.js (the tickets as markup, filters, search), loader.js (the 8-second refresh, through core/live_feed.js), index.js
static/js/order_history/ order history's detail panel: detail.js (the panel as markup, escaped), index.js (open, refund form, approve and reject in Rasova's sheets, redraw by the order's id)
static/js/setup/offers.js, offer_example.js  Setup, Offers: the form, Edit, and the example bill (offer_example.js, pure, the cart's own offer engine and tax sums)
static/js/setup/stations.js, station_agent.js  Setup, Kitchen Stations: the station cards, print mode, remove in Rasova's sheet; station_agent.js is the print agent's WebSocket (status, Test Print, network scan)
static/js/setup/printers.js, counter_pc.js  Setup, Printers: each printer's Save, Test print and Find printers; counter_pc.js is The counter PC card's line (when the agent last collected, from page-data and then every notifications answer, passed on by core/app.js as a "rasova:printing" event) and its Copy
static/js/inventory/purchase_orders.js, po_parts.js  Purchase orders: the New / Edit and Receive drawers; po_parts.js holds the sums and checks
static/js/menu/management.js, manage_parts.js  Menu management, both pages (full and cafe/franchise): dish form, availability, station, recipe lines, AI imports, branch sync, search; manage_parts.js holds the form fields, polling and the file post
static/js/<page>/    phase 2: one folder per remaining page, as above
static/css/rasova.css  the page frame (header, banners, loader, badges, checklist, install prompt)
static/css/billing.css, token_billing.css  the two billing pages; billing_parts.css is what their script draws
static/css/tables.css  the floor plan
static/css/kitchen.css the kitchen display
static/css/running_order.css the running order page
static/css/dashboard.css the owner's dashboard
static/css/qr_menu.css the guest QR menu
static/css/bill.css    the bill page; static/css/print/paper_58.css and paper_80.css set the receipt roll's width
static/css/public.css  pages with no app chrome (errors, suspended, login as it is migrated)
static/css/<app>/<template>.css  a page with no script of its own: its stylesheet, moved out of the template
                     as it was (14 Nov 2026), e.g. static/css/reports/audit_report.css
static/css/themes/     the theme tokens (--panel-bg, --text-main, --accent-gold, ...)
static/vendor/         third-party files Rasova serves itself; VENDOR.md lists versions and SHA-256
templates/core/base.html         the logged-in app shell
templates/core/public_base.html  no user, no chrome
```

## The header (one for every page, since 13 Nov 2026)

`templates/core/base.html` draws it: the brand (to the dashboard), the subtitle
"Page · Outlet", clock in/out, the alert badges, order history, the theme switch
and logout. A page fills only its slots:

| Block | What goes in it |
|---|---|
| `page_title` | the page's name; a breadcrumb may link its parent: `<a href="/inventory/board/">Inventory</a> / Variance` |
| `page_outlet` | the outlet named in the subtitle, only when it is not the user's own |
| `header_links` | the page's own buttons and links |
| `header_badges` | the alert badges; billing, tables and live orders use the wide ones |
| `header_theme` | the theme switch; only the kitchen replaces it |
| `header_status` | the printer chip, on the screens that print: `{% include "core/_printer_chip.html" %}` |

There is no `header_left` or `header_right` any more: Django silently ignores a
block the parent does not have, so `core/tests/test_one_header.py` fails on a page
that still uses one. The smoke walk checks every owner page has one brand, one
theme switch, one logout, none by `onclick`.

## A list with nothing in it yet

A new restaurant sees every list empty on day one. An empty list says what the
page is for and offers the one button that fills it:

- in a template: `{% include "core/_empty_state.html" with icon="grid-3x3-gap" title="No tables yet" text="..." href=url label="Add tables" %}`
  (`modal="#id"` instead of `href` opens one of the page's sheets);
- from a script: `emptyStateHtml({icon, title, text, href, label})` from `static/js/core/empty_state.js`.

A list drawn by a script also needs its loading and failed states, and a failure
is never shown as empty (the kitchen once said "All Caught Up" when the server
refused). `core/tests/test_empty_states.py` opens the first-day pages as a new
restaurant and checks that no owner page is blank.

## How a page gets its code

1. The view passes what the script needs as a dict: `{"mode": "token", "outlet_id": 3, ...}`. Addresses go in it
   too, reversed on the server with 0 for an id the script fills in (`orders.views.billing_core.billing_page_data`):
   a script never types an address by hand.
2. The template renders it once: `{{ page_data|json_script:"page-data" }}`.
3. The template loads its module in `{% block extra_js %}`:
   `<script type="module" src="{% static 'js/tables/index.js' %}"></script>`.
4. The module reads the data (`pageData("page-data")`), finds its root element, and
   handles clicks by `data-action`.
5. Which buttons a person gets is in the data too, asked of the views that take the tap:
   `core.decorators.may(user, view)` answers what that view's `role_required` and
   `feature_required` would (`orders.views.order_views.running_order_page_data`). A page never
   keeps its own list of roles, so a button never shows for a tap the server refuses, or hides
   from someone it lets through.

Modules run after the document is parsed and before `DOMContentLoaded`
handlers, so a module can touch the DOM at its top level.

## No globals

Nothing is published on `window`. A page module imports the shared objects
(`api`, `ui`, `theme`, `platform`, `orderQueue`, `paymentQueue`) from
`core/app.js`; `order_edit.js` gets the shared `ui` through its `configure()`.
The old bridge (`window.ui`, `window.apiClient`, `window.OrderEdit`,
`window.RasovaOffers`...) went on 15 Nov 2026, when the last inline page
script did; `core/tests/test_static_modules.py` fails on a new one.

## Testing

- `python manage.py test core.tests.test_frontend_js core.tests.test_frontend_hygiene core.tests.test_static_modules`
- `node --test "static/js/tests/*.test.mjs"` runs the module tests on their own.
- `python manage.py test orders.tests.test_billing_browser` runs the billing screens in Chromium (Playwright)
  against a live test server. `core/tests/browser.py` has the base class: `self.run_page(url, steps, user=...)`
  logs in, opens the page, runs each step's JavaScript in it and returns the results with every error the
  browser saw. Use it for a page whose module was just written: it is the only test that fails on a wrong id,
  a button without its `data-action`, or a module that throws while loading. Skipped without Playwright.
- `python manage.py test core.tests.test_browser_smoke_walk` opens every page the owner can reach in Chromium
  (about 80 seconds) and fails on an uncaught error, a console error, a static file that did not load, or
  stylesheet text on the page. Run it with any change to base.html, a shared module or a standalone template.
- A module takes its dependencies as arguments (`createClient({ fetchFn, ui, csrf })`)
  so a test hands it fakes; `app.js` builds the real ones. Keep that shape.
- After migrating a page, run `python -m core.tests.test_frontend_hygiene --write`
  (with `DJANGO_SETTINGS_MODULE=core.settings`) to lower its baseline entry, and
  look at the diff: only the migrated page's numbers should move.

## Updating a vendored library

Download the release's files to the same paths under `static/vendor/`, update
`VENDOR.md` (version, source, `sha256sum`), bump the version in `CHANGELOG.md`,
run the three tests above, and open the billing page once.
