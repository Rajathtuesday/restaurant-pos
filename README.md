# Rasova - Restaurant POS Platform

> POS and restaurant management for Indian restaurants: in the cloud, or on one small computer inside the restaurant with no internet (the Rasova box).  
> Django 6.0 · PostgreSQL · Celery + Redis · Multi-tenant SaaS · ESC/POS thermal printing.

**New here, or an AI assistant?** Read [`docs/RASOVA.md`](docs/RASOVA.md): the whole system in one file.

**Setting up a new restaurant?** [`docs/NEW_RESTAURANT_SETUP.md`](docs/NEW_RESTAURANT_SETUP.md): from "a restaurant said yes" to its first printed bill, step by step.
See [`CHANGELOG.md`](CHANGELOG.md) for what's changed recently.

---

## What Is Rasova

Rasova is a full-stack restaurant management platform built for Indian restaurants - fine dining, QSR counters, cafés, and pubs and bars. It handles the complete order lifecycle: table management, kitchen tickets, billing, thermal printing, inventory, reports, and an order history with a full audit trail.

Two things that make it different from existing Indian POS software:

1. **AI menu import** - photograph any printed or handwritten menu → Claude imports all items, categories, and prices in under 60 seconds. No manual data entry.
2. **Design** - built to look good. The billing screen, kitchen display, and QR menu are all significantly cleaner than Petpooja or POSist.

---

## Restaurant Types Supported

| Type | Key features |
|---|---|
| **Fine Dining** | Floor plan, table merge/transfer, waiter calls, kitchen display, split bill, reservations and CRM |
| **QSR / Franchise** | Token counter, Order Ready board, single-printer strip (bill + KOTs on one slip), pay-first flow |
| **Café** | Counter billing with daily tokens, QR menu, composition-scheme bills, parcel charge |
| **Pub / Bar** | The fine-dining set plus liquor billed under the state's VAT (never GST) on the same bill as food, and the offers engine (happy hour, buy N get M free) |

Each type gets its own default feature set (`core/features.py`). Owners and superusers can override individual features per outlet.

---

## Features

### Core POS
- Live floor plan with colour-coded table states (Free → Ordering → Preparing → Served → Billing → Cleaning)
- Section grouping on floor map with urgency highlighting (orange > 15min, red > 30min)
- Multi-item orders with modifiers, notes, and item-level discounts
- KOT (Kitchen Order Ticket) system with concurrency-safe numbering (`select_for_update`)
- Live kitchen display - item status tracking (Preparing → Ready → Served → Bumped)
- Table merge, unmerge, and order transfer between tables: a table already merged, or one with its own open order, is refused; Unmerge works from any linked table and ends every merge connected to it
- Waiter call via QR - rate-limited to one call per 60 seconds per table
- Kitchen messages to waiter - "Delayed 15 mins", custom messages, scoped per waiter

### QSR Counter Mode
- Token ordering - sequential daily tokens with automatic assignment
- Pay-first flow - cashier collects payment, then slip prints
- **QSR strip printing** - bill + all KOTs print as one connected strip (partial cuts between, final full cut)
- Auto-KOT at payment - for no-KDS setups, KOTs are created at payment time
- Auto-reset after payment - screen clears for next customer after 2.5 seconds

### Tax and Bills
- **One tax engine** - `orders/services/tax_engine.py` is the only place tax is worked out; the browser preview (`static/js/cart_tax.js`) is a copy checked against it in CI
- **GST and liquor VAT on one bill** - food carries GST (CGST/SGST), liquor carries the state's VAT (Karnataka: 0% at the bar) and is never charged GST; a pub outlet can't use the composition scheme
- **Composition scheme** - prints a Bill of Supply with the statement the law requires and no GST lines
- **No GSTIN, no GST** - an outlet without a GSTIN never charges GST
- **Issued bills are locked** - a paid or closed bill is never re-totalled (`IssuedBillError`)
- **Bill numbers** - `CODE/2627/000123`, within the 16 characters GST Rule 46 allows
- **One bill layout** - `orders/services/bill_layout.py` builds the money lines for the printed, thermal, A4, PDF, WhatsApp and split bills alike
- **Golden bills** - thousands of known-correct bills (including 1,000 pub bills) are re-totalled on every test run

### Offers (pub outlets by default)
- Buy N get M free, % off and flat off, on chosen dishes or categories
- Time windows read as clock hours and days of the week, aligned to the business day (a 5 PM to 8 PM happy hour is exactly that)
- The price is locked when the line is added, so a round ordered at 7:55 keeps its happy hour price when paid at 9
- Shown on every bill as an Offers row; set up and edited at `/setup/offers/` with a live example bill and a change history
- Pure engine in `offers/engine.py`, mirrored in `static/js/offers.js`, cross-checked in CI

### Promos (every outlet)
- Whole-bill % or flat off, with an optional code, minimum order, dates (business day) and usage cap; made and edited at `/setup/promos/`
- The minimum follows the bill: void or comp dishes below it and the promo pauses (takes nothing off, the bill screen says why) until the bill is back at it
- A promo's uses are the bills holding it; the bill names it (`Promo HH20`) on every format; the audit report shows paid bills and what each gave
- One module sets a bill's discount (`orders/services/bill_discount.py`), and the database refuses a promo with nothing off
- The owner manages every promo, a manager only their own outlet's; a flat promo needs a minimum at least its own amount

### Thermal Printing
- **Browser-based** - `window.print()` via OS print dialog, works with any printer that has a Windows driver. Zero local installation.
- **ESC/POS network** - direct TCP to printer at port 9100. Works via local Celery worker on the same LAN.
- **Strip mode** - QSR: receipt → partial cut → KOT 1 → partial cut → KOT N → full cut
- **Split mode** - Fine dining: bill = full cut (customer copy), KOTs = partial cuts (kitchen chain)
- SAC code (996331) printed on every bill - GST compliance
- GSTIN, FSSAI, address, and phone printed on header
- `python manage.py preview_print <order_id>` - see exact output without a printer

### Billing and Payments
- Split billing - multiple payment methods on one order
- Partial payments - collect in stages
- Split-bill QR accuracy - both the plain UPI QR and the Razorpay QR quote the actual amount being collected (a split share, not the full remaining balance), and the same corrected QR is what prints on the receipt
- Payment methods - Cash, UPI, Card (configurable per outlet), Razorpay UPI QR (dynamic, webhook-confirmed, supports quoting a partial/split amount)
- Offline cash payments - a bill can be closed and paid in cash with no internet connection; queues locally and syncs automatically once reconnected
- Discounts - percentage or flat, on the whole bill or one dish; every one typed by hand needs a reason, and cashiers and captains are held to the outlet's staff discount limit (set it in Outlet Settings)
- Complimentary items - mark individual items as ₹0
- Refunds - two-level approval (manager/owner required)
- GST-compliant bills - per-item GST rates, CGST/SGST split, GSTIN, FSSAI, SAC code
- Thermal receipt page - `/thermal-receipt/<id>/` auto-prints via browser

### Order History
- Searchable, filterable list of all past orders - `/history/`
- Filters: date range, status, payment method, source, staff, free-text search
- Role-scoped: owner = all orders, cashier = 30 days, waiter = today only
- Slide-in detail panel: items (including voided with reasons), payments, audit trail
- Full audit trail - who voided what, who applied discounts, when order was paid
- CSV export (owner/manager only, max 2,000 rows per export)
- Handles: deleted menu items, split payments, refunds, complimentary orders, QR orders

### Inventory
- Real-time stock deduction on KOT send
- Recipe management - link ingredients to menu items
- Low stock alerts with configurable thresholds
- Purchase orders

### Android Print App
- **Phone-only printing** - the Rasova Android app polls the print queue and sends ESC/POS to network thermal printers, so a counter needs only a phone and a printer (see `PRINTING_SYSTEM.md`)
- **Paused since 27 Nov 2026**: work on the app stopped and its download came off rasova.net (a phone try found the wrong logo and colours and endless loading after a scan). In the cloud, printing goes through the PC print agent (`agent/rasova_agent.py`); a Rasova box still serves app 1.3.0 on Connect a device. The app is signed with Rasova's own release key (see `rasova_android/README.md`)

### Ordering
- QR self-ordering - customer scans → views menu → places order → appears for staff approval
- Live order status for guests - a floating status button on the QR menu opens a slide-up sheet with a Received → Preparing → Ready → Served timeline, polling automatically until the order is done
- AI menu importer - photograph any menu format → imported by Claude (Anthropic)
- Aggregator webhooks - Zomato/Swiggy order ingestion with HMAC signature verification and idempotency

### Reports
- Daily and hourly sales
- Item and category performance
- Kitchen and waiter performance
- Payment method breakdown
- Dashboard metrics (owner view with live auto-refresh)

### Multi-tenancy and Access Control
- Every DB query scoped to `tenant + outlet` - zero cross-restaurant data leakage
- Feature flags per tenant type (fine dining / QSR / café) with per-outlet overrides
- Role-based access: Owner, Manager, Cashier, Waiter, Chef
- **Superuser control panel** - `/superuser/` - create restaurants, configure printers, apply feature presets, manage staff. No Django admin needed for setup.
- 34 configurable feature flags - toggle per restaurant without code changes

### Background Tasks (Celery + Redis)
- Thermal printing is async - payment response returns in ~12ms, printer runs in background
- Task idempotency - Redis key prevents double-printing on task retry
- Worker isolation - `RASOVA_TENANT_ID` + `RASOVA_OUTLET_ID` env vars scope each local worker to one restaurant
- Graceful fallback - if Redis is unreachable, falls back to synchronous print

### Rasova Box (the offline edition)
- **The whole app on one mini PC in the restaurant**, reached at `http://rasova.local` over the restaurant's Wi-Fi, with no internet; `RASOVA_EDITION=box` (`box/` app)
- **No source code on the box** - every module is compiled to machine code with Cython (`box/docker/compile.py`); the build fails if any source is left, and the whole test suite runs against the compiled code
- **Signed licence** (Ed25519, checked offline, tied to the box): 14-day trial, 14 days' grace, then no new orders while open bills still finish; a replacement box restored from backups works for 14 days on the old licence
- **Nightly backup** at 4:30 am to a backup drive, checked before it's kept; restore loads into a new database and swaps it in, keeping the old one as the undo
- **Signed updates from a pen drive** - checked twice, refused while bills are open, backed up first, health-checked, and undone automatically if the new version doesn't start; `rasova-box rollback` by hand
- **Prints straight to the printers' IPs** (no agent), including its own print queue
- Internet features are off on a box: QR ordering, waiter call, feedback, Zomato/Swiggy, Razorpay, WhatsApp, email, the importers
- How to build, install, license, update and support one: [`docs/BOX_GUIDE.md`](docs/BOX_GUIDE.md)

---

## Tech Stack

| Layer | Technology |
|---|---|
| Backend | Django 6.0 |
| Database | PostgreSQL (16 in CI, 18 in production) |
| Task queue | Celery 5.6 + Redis 7 |
| Web server | Nginx + Gunicorn |
| Auth protection | django-axes (brute-force lockout) |
| Static files | WhiteNoise |
| Error tracking | Sentry |
| Printing | python-escpos (ESC/POS thermal) + browser `window.print()` |
| Deployment | GitHub Actions CI/CD |
| Media and backups | Cloudflare R2 (S3-compatible) through django-storages and boto3 |
| PDF invoices | WeasyPrint |
| AI menu and recipe import | Claude (Anthropic SDK): Sonnet 5.5 for menus, Haiku 5.5 for recipes |
| WhatsApp | Twilio or Meta Cloud API (bill receipts, subscription invoices) |
| Payments | Razorpay (dynamic UPI QR, subscription payment links) |

---

## Project Structure

```
f:\pos\
├── accounts/           User auth, roles, login, dashboard, superuser panel
│   └── views/          auth_views, dashboard_views, feature_views, superuser_views
├── agency/             Multi-client agency management
├── billing/            Rasova's own subscription billing: invoices, Razorpay payment links, WhatsApp and email delivery
├── box/                The offline edition: first-run setup, licence, backups, restore, updates, Box health
│   ├── docker/         The compiled image (compile.py, Dockerfile, compose.yml, entrypoint)
│   └── host/           install.sh and the box's own rasova-box command
├── core/               Settings, middleware, decorators, Celery app, features
├── crm/                Guest profiles, loyalty, reservations
├── finance/            Expense tracking
├── inventory/          Stock, recipes, deduction, purchase orders
├── kitchen/            Kitchen display, KOT batches, kitchen-to-waiter messages
├── menu/               Categories, items, modifiers, GST, QR digital menu
│   └── views/          customer, management, item, category, modifier, gst, ai
├── devtools/           Load-test and demo tooling (management commands)
├── notifications/      In-app notification system
├── offers/             Offers engine (happy hour, buy N get M free) and offer setup
├── orders/             Core POS - orders, KOT, billing, payments, history
│   ├── management/     Management commands (preview_print, seed, audit, stress test)
│   ├── services/       9 service modules (order, payment, split, tax, void, inventory, printing, events, locking)
│   ├── tasks.py        Celery tasks - print_kot_task, print_bill_task
│   ├── tests/          Financial, tax, security, API and concurrency tests, plus golden bills
│   └── views/          billing_core, payment, discount, print, kitchen, table, history
├── payments/           Razorpay QR codes and refunds
├── printing/           Print jobs
├── promos/             Promotions
├── reports/            8 report services + dashboard metrics
├── setup/              Kitchen stations, payment config, onboarding wizard
│   └── views/          core, promo, onboarding, aggregator
├── shifts/             Cash sessions, shift management, reconciliation
├── tablemerge/         Table merge and unmerge
├── tenants/            Tenant and outlet models (includes SAC code field)
├── tokens/             QSR daily token counters and token orders
├── waiter/             Waiter calls
├── scripts/backup/     Nightly dump, WAL archiving, restore drill, health check
├── public/             Static marketing pages served by WhiteNoise (/, /compare/, one page per outlet type)
└── templates/
    └── core/base.html  Master layout - notification poller, dark mode, theme
```

---

## Local Development

### Prerequisites

- Python 3.12+
- PostgreSQL 18
- Redis (for Celery) - `docker run -d -p 6379:6379 redis:alpine`
- Git

### System Requirements

| | Minimum | Recommended (production) |
|---|---|---|
| CPU | 1 vCPU | 2 vCPU |
| RAM | 1 GB | 2 GB+ |
| Disk | 10 GB | 20 GB+ (grows with order history + media) |
| DB | PostgreSQL 18, co-located or managed | PostgreSQL 18, managed (RDS or equivalent) if budget allows |
| Cache/queue | Redis 7 | Redis 7 |

Production today runs on a **1 vCPU / 1 GB RAM** instance (AWS t3.micro) with Postgres, Redis, gunicorn (`--workers 2 --threads 4`), and a Celery worker all co-located on the same box. This is the *minimum* row above, not the recommended one, and it's genuinely tight: little headroom before swap kicks in under real concurrent load. Per-gunicorn-worker memory measured directly under sustained load (see [`LOAD_TESTING.md`](docs/LOAD_TESTING.md)'s soak test) sits around 90-105 MB; with 2 workers that's already 200 MB+ before Postgres, Redis, Celery, and the OS itself are accounted for.

**Recommended minimum for production** is a **2 vCPU / 2 GB RAM** instance (e.g. AWS t3.small), which gives enough headroom for the current gunicorn config plus Postgres/Redis/Celery without relying on burst CPU credits or swap. Scale up further (2 vCPU / 4 GB, e.g. t3.medium) if adding more tenants, increasing `--workers`/`--threads`, or increasing Celery concurrency.

These figures come from the app's own configuration and measured per-process footprint, not from live production monitoring (no SSH-based metrics collection is wired up yet). Before committing to a resize, use the load-testing tooling in [`LOAD_TESTING.md`](docs/LOAD_TESTING.md), specifically a soak test run directly on whichever instance size you're evaluating, to get a real, current answer rather than an estimate.

### Installation

```bash
git clone https://github.com/Rajathtuesday/restaurant-pos.git rasova
cd rasova

python -m venv .venv
# Windows:
.venv\Scripts\activate
# Mac/Linux:
source .venv/bin/activate

pip install -r requirements.txt
cp .env.example .env   # edit with your values
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

### Run Everything (3 terminals)

```bash
# Terminal 1 - Django
python manage.py runserver 0.0.0.0:8000

# Terminal 2 - Celery worker (background printing)
celery -A core worker --loglevel=info -Q printing,default

# Terminal 3 - Redis (if not running as a service)
docker run -d -p 6379:6379 redis:alpine
```

Visit `http://localhost:8000` → log in as superuser → go to `/superuser/` to create your first restaurant.

**Alternative: Docker Compose** - `docker-compose up` brings up Postgres, Redis, the web server, and both a Celery worker and Celery beat (needed for the app's scheduled tasks) in one command, reading config from `.env`. This is a local/dev convenience, not how production is actually deployed - see [`docs/DEPLOY.md`](docs/DEPLOY.md) for the real EC2 runbook.

### Preview Printing Without a Printer

```bash
python manage.py preview_print --list          # show recent orders
python manage.py preview_print <order_id>      # fine-dining mode
python manage.py preview_print <id> --strip    # QSR strip mode
python manage.py preview_print <id> --width 32 # 58mm paper
```

---

## Environment Variables

```env
# Django
SECRET_KEY=your-50-char-secret
DEBUG=False
ALLOWED_HOSTS=yourdomain.com,YOUR_SERVER_IP
BASE_URL=https://yourdomain.com

# Database
DB_ENGINE=django.db.backends.postgresql
DB_NAME=rasova_db
DB_USER=rasova_user
DB_PASSWORD=your-password
DB_HOST=localhost
DB_PORT=5432

# Redis + Celery
REDIS_URL=redis://127.0.0.1:6379/0

# Local Celery worker isolation (set on the device in the restaurant)
RASOVA_TENANT_ID=1    # only process jobs for this tenant
RASOVA_OUTLET_ID=1    # only process jobs for this outlet

# Error tracking
SENTRY_DSN=https://your-key@sentry.io/project-id

# AI menu and recipe import (Claude). Without it the AI is off.
ANTHROPIC_API_KEY=your-anthropic-api-key
# AI_MENU_MODEL=claude-sonnet-5-5
# AI_RECIPE_MODEL=claude-haiku-5-5

# WhatsApp bills (optional)
# META_WHATSAPP_TOKEN=your-token
# META_WHATSAPP_PHONE_ID=your-phone-id

# Public live demo -- /live-demo/?key=<this> skips the trailer-mode
# restrictions (see accounts/demo_restrictions.py). Leave unset and the
# key can never match, so every visitor gets the restricted demo by
# default -- fail closed, not fail open.
DEMO_FOUNDER_KEY=some-long-random-string

# Encrypted model fields (required) -- a Fernet key
FIELD_ENCRYPTION_KEY=your-fernet-key

# Media storage on Cloudflare R2 (S3-compatible). Leave AWS_STORAGE_BUCKET_NAME
# empty and media is saved on local disk instead.
AWS_STORAGE_BUCKET_NAME=your-public-media-bucket
AWS_ACCESS_KEY_ID=your-r2-access-key
AWS_SECRET_ACCESS_KEY=your-r2-secret
AWS_S3_ENDPOINT_URL=https://<account-id>.r2.cloudflarestorage.com
AWS_S3_CUSTOM_DOMAIN=media.yourdomain.com

# Database backups -- a separate PRIVATE bucket (see docs/MEDIA_AND_BACKUPS.md)
R2_BACKUP_BUCKET=rasova-backups
R2_BACKUP_RETAIN_DAYS=30          # nightly dumps are kept this long
R2_BASE_BACKUP_RETAIN_WEEKS=4     # weekly base backups, and the WAL after them, are kept this long
R2_STORAGE_WARN_GB=8              # the health check warns above this total (the R2 free tier is 10)

# Subscription billing (Rasova's own Razorpay account, not a restaurant's)
RASOVA_RAZORPAY_KEY_ID=
RASOVA_RAZORPAY_KEY_SECRET=
RASOVA_RAZORPAY_WEBHOOK_SECRET=

# WhatsApp through Twilio (the alternative to the Meta variables above)
TWILIO_ACCOUNT_SID=
TWILIO_AUTH_TOKEN=
TWILIO_WHATSAPP_FROM=whatsapp:+14155238886

# Email sending (invoices, digests)
EMAIL_USER=
EMAIL_PASSWORD=

# The Rasova box (offline edition). All set by the box image and rasova-box
# install; the cloud leaves them unset.
# RASOVA_EDITION=box                  # cloud (the default) or box
# RASOVA_VERSION=1.0.0                # shown on Box health
# BOX_BACKUP_DIR=/backups
# BOX_LICENSE_FILE=/data/license.json
# BOX_MACHINE_ID_FILE=/etc/machine-id
# LOG_DIR=/data/logs                  # where the app's logs go (default: logs/ in the project)

# Production hardening, all optional and safe by default
# ADMIN_URL=admin/
# SECURE_SSL_REDIRECT=False
# CSRF_TRUSTED_ORIGINS=https://*.yourdomain.com,https://yourdomain.com
# SESSION_COOKIE_DOMAIN=.yourdomain.com
# AXES_FAILURE_LIMIT=5
# DB_CONN_MAX_AGE=60
```

---

## Backups and Media Storage

Media (logos, menu images) and database backups both live on Cloudflare R2, in two separate buckets: one public for media, one private for backups.

- **Nightly dump** - `scripts/backup/backup_to_r2.py` streams a gzip-compressed `pg_dump` straight to the private bucket, with flat memory use and no size ceiling. 30 days are kept by default.
- **Point-in-time recovery** - Postgres ships every finished WAL segment to R2 (`archive_wal_to_r2.py`), and a weekly physical base backup (`base_backup_to_r2.py`) is the anchor those segments replay onto. A server failure no longer loses up to a day of orders.
- **Health check** - `check_wal_archiving_health.py` runs every 15 minutes: the archiver's own status, any backlog of unarchived WAL on disk, and total R2 usage against the free tier.
- **Restore** - `restore_wal_from_r2.py` fetches segments during a recovery, and `restore_drill.py` rehearses a restore into a throwaway database. Practise it before you need it.

Bucket setup, the one-time server steps, the restore procedure and troubleshooting are in [`docs/MEDIA_AND_BACKUPS.md`](docs/MEDIA_AND_BACKUPS.md).

---

## Thermal Printing Architecture

Rasova supports two printing modes:

**Browser printing** (zero local installation):
```
Browser → window.print() → OS print dialog → select printer → prints
Requires: printer driver installed on the cashier's computer
Works with: USB or LAN printers that have Windows/Mac drivers
```

**ESC/POS via local Celery worker** (full control):
```
Cloud Django → Redis → Local Celery worker → TCP:9100 → Printer
Requires: one always-on device on the restaurant LAN (Raspberry Pi, spare laptop)
Works with: any ESC/POS network printer (LAN port required)
```

**On a Rasova box** (the offline edition), the server is already inside the restaurant:
```
Browser → Rasova box (on the restaurant's Wi-Fi) → TCP:9100 → Printer
Requires: nothing else; the box also prints its own print queue
```

For QSR with a single counter printer - both bill and KOTs print together as one strip, customer carries it to the food counter.

---

## Management Commands

```bash
# Printing
python manage.py preview_print --list
python manage.py preview_print <order_id> --strip --width 40

# Data and testing
python manage.py seed_restaurant          # seed test data
python manage.py test_pos_flow            # run the full POS flow
python manage.py simulate_restaurant_rush # stress test concurrency
python manage.py audit_pos                # check data integrity
python manage.py reset_pos                # clear POS data (dev only)

# Load testing (concurrency correctness + HTTP capacity + sustained soak test)
python manage.py load_test                # see docs/LOAD_TESTING.md for the full guide
python manage.py http_rush_test --host http://127.0.0.1:8000

# Public live demo (/live-demo/) -- idempotent, safe to run any time.
# Runs automatically every 2 hours via Celery beat; use by hand to reset
# on demand instead of waiting for the next scheduled run.
python manage.py reset_demo_tenant

# Database diagrams in docs/diagrams/, drawn from the models (needs Graphviz)
python manage.py make_model_diagrams

# Rasova box: on Rasova's PC (the signing keys live only there)
python manage.py sign_box_license --box-id <id> --customer "Copper Tap" --expires 2027-10-31 --out licence.json
python manage.py make_box_bundle --release 1.0.0 --out <folder>
# On a box (rasova-box runs these for you)
python manage.py box_status
python manage.py box_backup
```

Full guide to what each load-test phase checks and how to read its output: [`LOAD_TESTING.md`](docs/LOAD_TESTING.md).

---

## Tests

**2,627 Python tests and 335 Node tests for the page scripts (19 November 2026), plus the Android app's unit tests. All passing. CI runs everything, the Playwright browser tests included; locally they skip where Playwright isn't installed. The same suite also runs against the compiled box code (see [`docs/BOX_GUIDE.md`](docs/BOX_GUIDE.md)).**

```bash
python manage.py test --noinput --parallel 8             # all tests, about 14 minutes
python -m core.fast_tests --keepdb                       # money, isolation, frontend guards, about 90 s
node --test --test-reporter=tap "static/js/tests/*.test.mjs"   # the page scripts, a few seconds
python manage.py test --keepdb                           # all tests, one process
python manage.py test orders.tests.test_critical         # critical paths
python manage.py test orders.tests.test_financial_flows  # payment flows
python manage.py test accounts tenants setup menu        # individual apps
```

Blank the R2 variables when running tests locally (`AWS_ACCESS_KEY_ID= AWS_SECRET_ACCESS_KEY= AWS_STORAGE_BUCKET_NAME= AWS_S3_ENDPOINT_URL= AWS_S3_CUSTOM_DOMAIN=`), because `.env` holds the production media keys. The full strategy is in [`docs/TESTING_STRATEGY.md`](docs/TESTING_STRATEGY.md).

Test coverage includes:
- Financial accuracy (Decimal math, GST rounding, no float bugs)
- Tenant isolation (cross-restaurant data access blocked)
- Role-based access (waiter cannot pay; a cashier or captain discounts only up to the outlet's staff limit, needs a reason for every manual discount, and cannot close a bill without payment)
- Concurrency (double-payment race condition, KOT number uniqueness under load)
- Celery task idempotency (print job cannot fire twice)
- API endpoints (notification, kitchen data, tables data)
- Feature flag logic (defaults + overrides per tenant type)
- Tax maths against golden bills, and the browser copies of the tax and offers engines run in Node against the Python ones
- The public site: every page in `public/` is listed, indexable on rasova.net, moved off subdomains and in the sitemap
- The box: licences, backups and real restores, signed update bundles, the box printing its own queue, and that every app goes into the box image

---

## Architecture Notes

### Multi-Tenancy
Every DB query is scoped by `tenant + outlet`. `TenantMiddleware` resolves the tenant from the subdomain for routing and branding; query scoping comes from the logged-in user (`ContextLoggingMiddleware`). `@tenant_required` enforces isolation on every view. A bug cannot accidentally expose one restaurant's data to another.

### Financial Integrity
All payment operations use `select_for_update()` to prevent race conditions. `Decimal` arithmetic throughout - no float math on money. Refund rows excluded from payment validation. KOT numbers use `select_for_update()` on `DailyKOTCounter` to guarantee uniqueness under concurrent load; they start from 1 each business day but never repeat within one order (an order open across the day's start skips the numbers it holds). Send to Kitchen tapped twice makes one KOT. Every order request and every payment carries an id, so a retry is answered, never recorded twice. Merges and transfers lock their tables in id order.

### Printing Isolation
On rasova.net every print (bill, KOT, payment strip, reprint, test page) goes into the outlet's own print queue with its printer's address; the print agent on the restaurant's counter PC collects only its outlet's jobs (the outlet's print key, in the `X-Agent-Key` header) and sends them to the printers on its Wi-Fi. A Rasova box prints directly, since it is on the restaurant's network. Task idempotency keys in Redis prevent double-printing (or double-queueing) on retry, and tasks expire after 30 minutes. A Celery worker run inside a restaurant can still be scoped to it with `RASOVA_TENANT_ID` and `RASOVA_OUTLET_ID`.

### Public Website and Search
The marketing pages are static files in `public/`, served by WhiteNoise. `core/public_pages.py` lists them once; `sitemap.xml` and `SearchIndexingMiddleware` both read that list. Only those pages (on rasova.net) and a restaurant's guest menu (on its subdomain) can be indexed; every other HTML page is sent with `X-Robots-Tag: noindex`, and copies of the marketing pages on subdomains or www redirect to rasova.net.

### The Box Edition
One codebase, two editions. `RASOVA_EDITION=box` sets `settings.BOX`; `box.edition` turns the internet features off (`BOX_OFF_FEATURES`, checked in `has_feature`) and answers 404 for their pages (`OFF_PATHS`, in `BoxMiddleware`). On a box, login stays on the address typed (no subdomains) and links are built from the request. A new feature that needs the internet goes on those two lists; a new app goes into `box/docker/Dockerfile.dockerignore` (a test fails until it does).

### Service Layer
Business logic lives in `orders/services/` - 9 service modules, none of which know about HTTP. Views are thin: validate input → call service → return response.

---

## Security

- **Brute-force protection** - django-axes, first among the authentication backends so a locked name is refused even with the right password. 5 wrong passwords for one name from one address lock that name there for an hour (never the whole address: a pub's phones share one); 20 for one name from anywhere lock it everywhere. Owners and managers press Unlock on Setup > Staff; an owner locked out of their own account waits the hour or Rasova staff run `manage.py axes_reset_username <name>`. Scoped by the real visitor IP (see below). Login rate limit: 10 a minute per name and address, 60 a minute per address.
- **Real client IP resolution behind Cloudflare + Nginx** - `core.utils.get_client_ip()` believes nginx's `X-Real-IP` only from a trusted proxy (`TRUSTED_PROXY_IPS`), and `CF-Connecting-IP` only when that address is Cloudflare's (`CLOUDFLARE_IP_RANGES`); `X-Forwarded-For` is never believed. Used by axes, rate limiting and the aggregator allowlist, so a caller reaching the server around Cloudflare can't pick its own IP.
- **Tenant isolation** - every query scoped, cross-tenant access raises 403
- **Role-based access** - `@role_required` decorator on all sensitive endpoints
- **Feature gating** - `@feature_required` - disabled features return JSON 403 (not HTML) for API calls
- **`@tenant_required` superuser bypass** - superusers (`tenant=None` by design) no longer get locked out of views stacked with this decorator
- **HMAC webhook verification** - Zomato/Swiggy webhooks sign `"<X-Timestamp>.<body>"` with the outlet's secret (`orders/services/aggregator_webhook.py`), checked with `hmac.compare_digest` before any order data is read; a timestamp more than 5 minutes off is refused, and a repeated order ID answers 200 with the existing order
- **CSRF** - Django middleware + `CSRF_TRUSTED_ORIGINS` configured, cookie renamed (`csrftoken2`) to eliminate stale-duplicate-cookie collisions after a domain-scope change, and a custom `CSRF_FAILURE_VIEW` (`core.views.csrf_failure`) returns a friendly reload page for real navigation or clean JSON for fetch/apiClient calls, instead of Django's bare default 403
- **QR ordering is token-only** - `digital_menu()` used to also accept a plain `?table=<id>`, letting anyone enumerate table ids and receive that table's real secret `qr_token` with no scan required. Removed outright after confirming it had zero real callers.
- **Rate limiting** - `django-ratelimit` on public QR ordering endpoint (20 req/min per IP) and login (10/min)
- **Error tracking** - Sentry for production exceptions
- **Structured logging** - tenant/outlet context injected into every log record, including a dedicated `pos.security` / `logs/security.log` channel for CSRF and axes events

---

## Roadmap

**Done:**
- [x] Multi-tenant architecture with feature flags
- [x] Fine dining floor plan + QSR token counter
- [x] ESC/POS thermal printing + browser printing
- [x] QSR strip printing (bill + KOTs as one slip)
- [x] Celery + Redis async printing with idempotency
- [x] Superuser control panel for restaurant setup
- [x] Order history with audit trail and CSV export
- [x] SAC code (GST compliance) on all bills
- [x] AI menu and recipe import (Claude)
- [x] 2,000+ passing tests (financial, tax, security, concurrency, business-date accuracy), run in parallel
- [x] GitHub Actions CI/CD
- [x] Razorpay UPI QR - dynamic QR on the bill screen, auto-confirms via webhook, configured per outlet in Payment Methods setup
- [x] Offline write queue - orders placed during connectivity loss sync when back online (IndexedDB, `offlineQueue` in `templates/core/base.html`); extended to cash payment closure too (`offlinePaymentQueue`) - a bill can now be closed and paid in cash with no connection, and syncs once back online. UPI/card intentionally excluded - both require a live gateway round-trip to actually verify payment, which no client-side queue can fake without accepting an unconfirmed claim as real.
- [x] Real unit conversion across production capacity, COGS, inventory restore, and QSR deduction - previously four separate, silently-drifting implementations
- [x] Business-day-accurate reporting - every report (Z-report, owner dashboard, sales/item/category/table/kitchen/waiter breakdowns, inventory usage/wastage/cost, the tax-inspection view) now uses the outlet's actual business-day cutoff instead of a plain calendar date. A restaurant open past midnight no longer loses an entire evening's revenue from "today's" numbers.
- [x] Same fix applied separately to the actual CSV/Excel export layer (`export_services.py`) - a different module with its own independent date-filtering, missed in the first pass and caught by specifically re-auditing GSTR-1 for accuracy. GSTR-1 gets filed with the government, so this one mattered more than an internal report being off. 5 export functions fixed, each with a test proving the old code dropped a full evening's data.
- [x] Self-service staff account management - owner/manager can unlock a locked-out staff member (same password), reset their password, or deactivate/reactivate an account directly from the Staff page, no server access required. Deactivation force-ends any already-open session and preserves all historical shift/cash-session/order records rather than deleting them.
- [x] Mobile-responsive setup pages
- [x] GSTR-1 export - accountant-ready Excel report, B2CS sales plus the mandatory Table 12 HSN/SAC summary every GST filer needs regardless of turnover
- [x] Split-bill QR fix - the UPI and Razorpay QR codes on the bill screen used to always quote the order's full remaining balance even after a bill was split into per-person shares; both now quote the actual amount being collected, and the fix carries through to the printed receipt
- [x] Order status for QR-ordering guests - a floating status button + slide-up sheet with a live Received → Preparing → Ready → Served timeline, replacing a banner that used to sit under the header and push the whole menu down
- [x] Subscription billing - monthly invoices for restaurants with Razorpay payment links, delivered by WhatsApp and email
- [x] WhatsApp bill delivery - customer receipts and subscription invoices through Twilio or the Meta Cloud API
- [x] Self-serve live demo - `/live-demo/` signs a visitor into a seeded demo restaurant that resets every 2 hours and trades every hour from 6 AM to 11 PM, so today's sales and reports are never empty
- [x] Point-in-time database recovery - WAL archiving plus weekly base backups to R2, with a 15-minute health check
- [x] One tax engine with golden-bill tests; GST and liquor VAT on one bill; composition Bill of Supply; locked issued bills; GST-format bill numbers (Sept 2026)
- [x] Pub / bar outlet type and the offers engine with its setup screen and edit history (Oct 2026)
- [x] GSTR-1 Tables 8, 12 and 13 sheets
- [x] Outside security review fixed in full, and all 51 GitHub CodeQL alerts closed (Oct 2026)
- [x] Search indexing fixed and one public page per outlet type (Oct 2026)
- [x] Rasova box: the whole app offline on one computer in the restaurant, compiled, with signed licences and updates, nightly backups and automatic rollback (Oct 2026)

**Next:**
- [ ] Celery task monitoring - see pending and failed print jobs in UI
- [ ] Automatic recurring charge for the subscription fee (UPI Autopay) - today each invoice goes out with a payment link and the restaurant pays it
- [ ] External security audit
- [ ] Rasova box on real hardware: `install.sh` on a mini PC, a pull-the-plug test during service, real printers
- [ ] Rasova box and the cloud together (owner reports away from the restaurant): today a box is fully separate

---

## License

Proprietary. All rights reserved.  
© 2026 Rasova. Built in Bengaluru.

---

*Built solo. Shipped in months. Refined every day.*
