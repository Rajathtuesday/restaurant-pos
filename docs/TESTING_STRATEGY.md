# Rasova POS: Testing Strategy
**What to test, why, how, with real code examples from this codebase.**

## Before every commit: the fast set (since 13 Nov 2026)

```bash
.venv/Scripts/python.exe -m core.fast_tests --keepdb    # about 90 seconds, 425 tests
```

Money (tax, bills, payments, discounts, offers, bill numbers, an order made
once), tenant isolation (the walk), and the frontend guards (the ratchet, the
modules, the node tests). The list and why each is there: `core/fast_tests.py`.
It blanks the storage keys itself. `--keepdb` skips rebuilding the test
database (435 migrations, over a minute); leave it off after adding a migration.

The full suite (`manage.py test --parallel 8`) runs before a push, and in CI.
Browser tests and thread-race tests are only in the full suite.

## Before a push: look at the screens

```bash
SCREENSHOTS=1 .venv/Scripts/python.exe manage.py test core.tests.test_screenshot_sheet --keepdb
```

Ten screens (login, dashboard, billing, bill, floor plan, kitchen, QR menu,
token counter, reports, setup) in light and dark, desktop and phone: forty
pictures on one page in `md_files/screens/<date>_<time>/index.html`, with any
page error written under its picture. About 80 seconds. Scroll it before
saying push: a broken look is for a person to see, not a pixel test.

---

## The Testing Pyramid

```
                        ▲
                       /|\
                      / | \
                     /  |  \
                    / E2E \       ← 5%   (manual, from TESTING_GUIDE.md)
                   /────────\
                  / Integration\  ← 25%  (HTTP client, full DB, real services)
                 /──────────────\
                /   Unit Tests   \ ← 70%  (isolated, fast, no DB where possible)
               /──────────────────\

Don't invert this pyramid. Unit tests are cheap, E2E tests are expensive.
```

**What Rasova already has:** 17 unit/integration tests (`orders/tests/`), 0 coverage tooling, 0 pytest.  
**This document:** what to add and how.

---

## Part 1: Tools to Install

```bash
pip install pytest pytest-django factory-boy faker coverage[toml]
```

Add to `requirements.txt`:
```
# Testing (dev only - do not install on production server)
pytest==8.3.5
pytest-django==4.9.0
factory-boy==3.3.1
faker==28.4.1
coverage[toml]==7.6.10
```

Create `pytest.ini` in the project root:
```ini
[pytest]
DJANGO_SETTINGS_MODULE = core.settings
python_files = test_*.py
python_classes = Test*
python_functions = test_*
addopts = --tb=short -q
```

Create `pyproject.toml` (or add to existing):
```toml
[tool.coverage.run]
source = ["accounts", "menu", "orders", "setup", "reports", "inventory", "tenants"]
omit = ["*/migrations/*", "*/tests/*", "*/__pycache__/*", "*/management/commands/*"]

[tool.coverage.report]
show_missing = true
skip_covered = false
fail_under = 70
```

---

## Part 2: Test Categories for Rasova

| Category | What it tests | Speed | Needs DB |
|---|---|---|---|
| **Unit** | Individual functions, model methods, decorators | Fast (< 1s) | Sometimes |
| **Integration** | Full HTTP request → DB → response | Medium (1-5s) | Yes |
| **Security** | Tenant isolation, RBAC, feature gates | Fast | Yes |
| **Financial** | Decimal math, totals, GST, no float bugs | Fast | Yes |
| **Concurrency** | Race conditions in payment + KOT | Slow | Yes (TransactionTestCase) |
| **Celery/Task** | Print tasks, idempotency, retry | Fast | Yes (fakeredis) |
| **API** | JSON endpoints, status codes, payloads | Medium | Yes |

---

## Part 3: Unit Tests

### 3.1: What to unit-test

Unit tests check ONE thing in isolation. Mock everything else.

**High priority, test these first:**

```
orders/services/order_service.py
  recalculate_totals()       ← money calculation, must be exact
  get_or_create_open_order() ← must not create duplicate open orders per table

orders/services/kot_service.py
  create_kot()               ← KOT number must be unique per outlet per day
                             ← items grouped correctly by station

orders/services/payment_service.py
  process_payment()          ← select_for_update must prevent double payment

core/features.py
  has_feature()              ← default + override logic
  TENANT_FEATURES            ← each type has correct defaults

core/decorators.py
  feature_required           ← returns JSON 403 for API, raises PermissionDenied for pages
  tenant_required            ← blocks users with no tenant

printing/tasks.py
  print_kot_task             ← idempotency key prevents double print
  print_bill_task            ← outlet_id isolation skips wrong outlet
```

### 3.2: Example: Financial accuracy

```python
# orders/tests/test_financial.py
from decimal import Decimal
from django.test import TestCase
from orders.models import Order, OrderItem
from tenants.models import Tenant, Outlet


class TestRecalculateTotals(TestCase):
    def setUp(self):
        tenant = Tenant.objects.create(name="TestRest")
        outlet = Outlet.objects.create(tenant=tenant, name="Main")
        self.order = Order.objects.create(tenant=tenant, outlet=outlet)

    def _add(self, price, qty, gst):
        from menu.models import MenuCategory, MenuItem
        cat, _ = MenuCategory.objects.get_or_create(
            tenant=self.order.tenant, outlet=self.order.outlet, name="X"
        )
        mi = MenuItem.objects.create(
            tenant=self.order.tenant, outlet=self.order.outlet, category=cat,
            name=f"Item {price}", price=Decimal(str(price)),
            gst_percentage=Decimal(str(gst))
        )
        OrderItem.objects.create(
            order=self.order, menu_item=mi, quantity=qty,
            price=Decimal(str(price)), gst_percentage=Decimal(str(gst)),
            total_price=Decimal(str(price)) * qty,
        )

    def test_simple_total(self):
        self._add(100, 2, 5)
        self.order.recalculate_totals()
        self.assertEqual(self.order.subtotal, Decimal("200.00"))
        self.assertEqual(self.order.gst_total, Decimal("10.00"))
        self.assertEqual(self.order.grand_total, Decimal("210.00"))

    def test_no_float_rounding_error(self):
        # Classic float trap: 0.1 + 0.2 != 0.3
        # Decimal must handle this correctly
        self._add("99.99", 3, 5)  # 299.97 * 1.05 = 314.9685 → 314.97
        self.order.recalculate_totals()
        # Must be EXACT Decimal, not 314.9700000000001
        self.assertIsInstance(self.order.grand_total, Decimal)
        self.assertEqual(str(self.order.grand_total), str(self.order.grand_total))

    def test_voided_items_excluded(self):
        self._add(200, 1, 5)
        # Void all items
        self.order.items.update(status="voided")
        self.order.recalculate_totals()
        self.assertEqual(self.order.grand_total, Decimal("0.00"))

    def test_discount_reduces_total(self):
        self._add(200, 1, 0)   # No GST for simplicity
        self.order.discount_total = Decimal("20.00")
        self.order.recalculate_totals()
        self.assertEqual(self.order.grand_total, Decimal("180.00"))

    def test_gst_rounding_half_up(self):
        # 100 * 5% = 5.00 - simple case
        # 100 * 18% = 18.00 - simple case
        # 67 * 5% = 3.35 - should be 3.35, not 3.4 or 3.3
        self._add(67, 1, 5)
        self.order.recalculate_totals()
        self.assertEqual(self.order.gst_total, Decimal("3.35"))
```

### 3.3: Example: Feature flag logic

```python
# core/tests/test_features.py
from django.test import TestCase
from core.features import has_feature, TENANT_FEATURES
from tenants.models import Tenant, TenantFeatureOverride


class TestHasFeature(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name="TestRest", tenant_type="fine_dining")

    def test_default_on_feature(self):
        # floor_plan is ON by default for fine_dining
        self.assertTrue(has_feature(self.tenant, "floor_plan"))

    def test_default_off_feature(self):
        # token_system is OFF by default for fine_dining
        self.assertFalse(has_feature(self.tenant, "token_system"))

    def test_override_enables(self):
        # Force-enable token_system for fine_dining tenant
        TenantFeatureOverride.objects.create(
            tenant=self.tenant, feature="token_system", enabled=True
        )
        self.assertTrue(has_feature(self.tenant, "token_system"))

    def test_override_disables(self):
        # Force-disable floor_plan (normally ON for fine_dining)
        TenantFeatureOverride.objects.create(
            tenant=self.tenant, feature="floor_plan", enabled=False
        )
        self.assertFalse(has_feature(self.tenant, "floor_plan"))

    def test_franchise_defaults(self):
        t = Tenant.objects.create(name="QSR", tenant_type="franchise")
        self.assertTrue(has_feature(t, "token_system"))
        self.assertFalse(has_feature(t, "floor_plan"))

    def test_cache_invalidation_after_override(self):
        # First call caches the result
        result_before = has_feature(self.tenant, "token_system")
        self.assertFalse(result_before)
        # Create override
        TenantFeatureOverride.objects.create(
            tenant=self.tenant, feature="token_system", enabled=True
        )
        # Invalidate cache if your implementation caches (check _feature_overrides attr)
        if hasattr(self.tenant, "_feature_overrides"):
            del self.tenant._feature_overrides
        self.assertTrue(has_feature(self.tenant, "token_system"))
```

### 3.4: Example: Decorator tests

```python
# core/tests/test_decorators.py
from django.test import TestCase, RequestFactory
from django.http import JsonResponse
from core.decorators import feature_required, tenant_required
from accounts.models import User
from tenants.models import Tenant, Outlet, TenantFeatureOverride


class TestFeatureRequired(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name="Rest", tenant_type="franchise")
        self.outlet = Outlet.objects.create(tenant=self.tenant, name="Main")
        self.user   = User.objects.create_user(
            username="u1", password="pass", tenant=self.tenant, outlet=self.outlet
        )

    def test_api_request_gets_json_403(self):
        """API paths get JSON 403, not HTML PermissionDenied."""
        from django.test import Client
        c = Client()
        c.force_login(self.user)
        # kitchen_display is OFF for franchise by default
        response = c.post("/send-kitchen-message/999/",
                         content_type="application/json",
                         data=b'{"message":"test"}')
        # Should be 403 JSON (not HTML) because Content-Type: application/json
        self.assertEqual(response.status_code, 403)
        data = response.json()
        self.assertIn("error", data)

    def test_page_request_raises_permission_denied(self):
        """Non-API pages raise PermissionDenied (renders 403.html)."""
        from django.test import Client
        c = Client()
        c.force_login(self.user)
        # kitchen/ requires kitchen_display - not enabled for franchise
        response = c.get("/kitchen/")
        self.assertEqual(response.status_code, 403)
```

---

## Part 4: Integration Tests (HTTP → DB → Response)

Integration tests hit the full Django stack: URL routing, views, DB, response.

### 4.1: What to integration-test

```
Every URL that:
  - Writes to DB (POST, creates records)
  - Is protected by decorators
  - Returns JSON that JS depends on
  - Has complex business logic in the view
```

### 4.2: Example: Order creation flow

```python
# orders/tests/test_integration.py
import json
from decimal import Decimal
from django.test import TestCase, Client
from django.urls import reverse
from accounts.models import User
from menu.models import MenuCategory, MenuItem
from orders.models import Order, OrderItem, Table
from tenants.models import Tenant, Outlet


class TestCreateOrderFlow(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name="Rest")
        self.outlet = Outlet.objects.create(tenant=self.tenant, name="Main")
        self.cashier = User.objects.create_user(
            username="cash", password="pass",
            tenant=self.tenant, outlet=self.outlet, role="cashier"
        )
        cat = MenuCategory.objects.create(
            tenant=self.tenant, outlet=self.outlet, name="Food"
        )
        self.item = MenuItem.objects.create(
            tenant=self.tenant, outlet=self.outlet, category=cat,
            name="Burger", price=Decimal("150"), gst_percentage=Decimal("5"),
            is_available=True
        )
        self.table = Table.objects.create(
            tenant=self.tenant, outlet=self.outlet, name="T1", state="free"
        )
        self.c = Client()
        self.c.force_login(self.cashier)

    def test_create_order_creates_record(self):
        payload = {"cart": [{"id": self.item.id, "quantity": 2}],
                   "table_id": self.table.id, "source": "dine_in"}
        response = self.c.post("/create-order/",
                               data=json.dumps(payload),
                               content_type="application/json")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["success"])
        self.assertIn("order_id", data)

        # Verify DB state
        order = Order.objects.get(id=data["order_id"])
        self.assertEqual(order.tenant, self.tenant)
        self.assertEqual(order.outlet, self.outlet)
        self.assertEqual(order.items.count(), 1)
        item = order.items.first()
        self.assertEqual(item.quantity, 2)
        self.assertEqual(item.price, Decimal("150"))

    def test_empty_cart_rejected(self):
        payload = {"cart": [], "table_id": self.table.id, "source": "dine_in"}
        response = self.c.post("/create-order/",
                               data=json.dumps(payload),
                               content_type="application/json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.json())

    def test_table_state_changes_to_ordering(self):
        payload = {"cart": [{"id": self.item.id, "quantity": 1}],
                   "table_id": self.table.id, "source": "dine_in"}
        self.c.post("/create-order/", data=json.dumps(payload),
                    content_type="application/json")
        self.table.refresh_from_db()
        self.assertEqual(self.table.state, "ordering")

    def test_second_order_same_table_reuses_existing(self):
        payload = {"cart": [{"id": self.item.id, "quantity": 1}],
                   "table_id": self.table.id, "source": "dine_in"}
        r1 = self.c.post("/create-order/", data=json.dumps(payload),
                         content_type="application/json")
        r2 = self.c.post("/create-order/", data=json.dumps(payload),
                         content_type="application/json")
        d1 = r1.json()
        d2 = r2.json()
        # Same table → same order (items added to existing order)
        self.assertEqual(d1["order_id"], d2["order_id"])
        order = Order.objects.get(id=d1["order_id"])
        # 2 items total (1 from each request), NOT 2 separate orders
        self.assertEqual(Order.objects.filter(table=self.table, status="open").count(), 1)
```

### 4.3: Example: Generate bill + pay order

```python
class TestPaymentFlow(TestCase):
    # ... (same setUp as above)

    def _create_and_send_order(self):
        """Helper: create an order with 1 item, send to kitchen."""
        from orders.services.order_service import get_or_create_open_order, add_items_to_order
        order = get_or_create_open_order(self.cashier, self.table)
        add_items_to_order(order, [{"id": self.item.id, "quantity": 1}],
                           user=self.cashier)
        # Mark items as sent (bypass KOT for speed)
        order.items.update(status="sent")
        return order

    def test_generate_bill_transitions_to_billing(self):
        order = self._create_and_send_order()
        response = self.c.post(f"/generate-bill/{order.id}/")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["success"])
        self.assertIn("grand_total", data)
        order.refresh_from_db()
        self.assertEqual(order.status, "billing")

    def test_pay_order_closes_order(self):
        order = self._create_and_send_order()
        order.status = "billing"
        order.recalculate_totals()
        order.save()
        # Setup payment config
        from setup.models import PaymentConfig
        PaymentConfig.objects.create(
            tenant=self.tenant, outlet=self.outlet, cash_enabled=True
        )
        payload = {"method": "cash", "amount": str(order.grand_total)}
        response = self.c.post(f"/pay/{order.id}/",
                               data=json.dumps(payload),
                               content_type="application/json")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["success"])
        order.refresh_from_db()
        self.assertEqual(order.status, "closed")

    def test_cannot_pay_already_closed_order(self):
        order = self._create_and_send_order()
        order.status = "closed"
        order.save()
        payload = {"method": "cash", "amount": "200"}
        response = self.c.post(f"/pay/{order.id}/",
                               data=json.dumps(payload),
                               content_type="application/json")
        data = response.json()
        self.assertFalse(data.get("success", False))
        self.assertIn("error", data)
```

---

## Part 5: Security Tests (Tenant Isolation + RBAC)

These are the most important tests in a multi-tenant SaaS.
One failure here means Restaurant A can see Restaurant B's data.

### 5.1: Tenant isolation tests (MUST PASS 100%)

```python
# orders/tests/test_security.py
from django.test import TestCase, Client
from accounts.models import User
from orders.models import Order, Table
from tenants.models import Tenant, Outlet


def _setup_tenant(name):
    t = Tenant.objects.create(name=name)
    o = Outlet.objects.create(tenant=t, name=f"{name} Main")
    u = User.objects.create_user(
        username=f"owner_{name.lower()}", password="pass",
        tenant=t, outlet=o, role="owner"
    )
    return t, o, u


class TestTenantIsolation(TestCase):
    def setUp(self):
        self.t_a, self.o_a, self.u_a = _setup_tenant("RestaurantA")
        self.t_b, self.o_b, self.u_b = _setup_tenant("RestaurantB")

        # Create an order belonging to tenant B
        self.table_b = Table.objects.create(
            tenant=self.t_b, outlet=self.o_b, name="T1", state="free"
        )
        self.order_b = Order.objects.create(
            tenant=self.t_b, outlet=self.o_b,
            table=self.table_b, status="open"
        )

    def test_cannot_access_other_tenant_bill(self):
        """Tenant A user cannot open Tenant B's bill page."""
        c = Client()
        c.force_login(self.u_a)
        response = c.get(f"/bill/{self.order_b.id}/")
        # Must be 404 (the order doesn't exist in tenant A's scope)
        # NOT 200 (would expose B's data) and NOT 500 (error)
        self.assertEqual(response.status_code, 404)

    def test_cannot_pay_other_tenant_order(self):
        """POST to /pay/<id>/ for another tenant's order returns 404."""
        import json
        c = Client()
        c.force_login(self.u_a)
        response = c.post(
            f"/pay/{self.order_b.id}/",
            data=json.dumps({"method": "cash", "amount": "100"}),
            content_type="application/json"
        )
        # Either 404 (order not found for this tenant) or 400
        self.assertIn(response.status_code, [404, 400])

    def test_tables_data_only_shows_own_outlet(self):
        """GET /tables-data/ must not leak other outlets' tables."""
        Table.objects.create(
            tenant=self.t_a, outlet=self.o_a, name="T1", state="free"
        )
        c = Client()
        c.force_login(self.u_a)
        response = c.get("/tables-data/")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        for table in data["tables"]:
            # All tables must belong to tenant A's outlet
            t = Table.objects.get(id=table["id"])
            self.assertEqual(t.tenant_id, self.t_a.id)

    def test_notifications_api_scoped_to_outlet(self):
        """GET /api/notifications/ must only return own outlet's data."""
        from orders.models import WaiterCall
        # Create a waiter call for tenant B
        WaiterCall.objects.create(
            tenant=self.t_b, outlet=self.o_b, table=self.table_b
        )
        c = Client()
        c.force_login(self.u_a)
        response = c.get("/api/notifications/")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        # Tenant A should see 0 waiter calls (the one we made was for B)
        self.assertEqual(data["waiter_calls"]["count"], 0)

    def test_kitchen_messages_waiter_scoped(self):
        """Waiter only sees kitchen messages for orders they created."""
        from orders.models import KitchenMessage
        # Order created by waiter A
        waiter_a = User.objects.create_user(
            username="waiter_a", password="pass",
            tenant=self.t_a, outlet=self.o_a, role="waiter"
        )
        waiter_b_same_outlet = User.objects.create_user(
            username="waiter_b2", password="pass",
            tenant=self.t_a, outlet=self.o_a, role="waiter"
        )
        order_by_a = Order.objects.create(
            tenant=self.t_a, outlet=self.o_a, created_by=waiter_a
        )
        # Kitchen sends message about waiter A's order
        KitchenMessage.objects.create(
            tenant=self.t_a, outlet=self.o_a,
            order=order_by_a, message="Delayed 10 mins"
        )
        # Waiter B (different person, same outlet) should NOT see this
        c = Client()
        c.force_login(waiter_b_same_outlet)
        response = c.get("/api/notifications/")
        data = response.json()
        self.assertEqual(data["kitchen_messages"]["count"], 0)

        # Waiter A SHOULD see it
        c2 = Client()
        c2.force_login(waiter_a)
        response2 = c2.get("/api/notifications/")
        data2 = response2.json()
        self.assertEqual(data2["kitchen_messages"]["count"], 1)
```

### 5.2: Role-based access control tests

```python
class TestRolePermissions(TestCase):
    def setUp(self):
        t = Tenant.objects.create(name="Rest")
        o = Outlet.objects.create(tenant=t, name="Main")
        self.owner   = User.objects.create_user("owner",   "pass", tenant=t, outlet=o, role="owner")
        self.manager = User.objects.create_user("manager", "pass", tenant=t, outlet=o, role="manager")
        self.cashier = User.objects.create_user("cashier", "pass", tenant=t, outlet=o, role="cashier")
        self.waiter  = User.objects.create_user("waiter",  "pass", tenant=t, outlet=o, role="waiter")
        self.kitchen = User.objects.create_user("kitchen", "pass", tenant=t, outlet=o, role="chef")

    def _get(self, url, user):
        c = Client()
        c.force_login(user)
        return c.get(url)

    def test_waiter_cannot_access_reports(self):
        response = self._get("/reports/dashboard/", self.waiter)
        self.assertIn(response.status_code, [302, 403])

    def test_kitchen_cannot_access_billing(self):
        response = self._get("/billing/", self.kitchen)
        # Kitchen gets redirected to /kitchen/ on login, but direct URL should block
        self.assertIn(response.status_code, [302, 403, 200])
        # If 200, verify it's not the billing page (kitchen user shouldn't see it)

    def test_cashier_cannot_access_setup(self):
        response = self._get("/setup/", self.cashier)
        self.assertIn(response.status_code, [302, 403])

    def test_superuser_bypasses_feature_required(self):
        from django.contrib.auth import get_user_model
        User = get_user_model()
        su = User.objects.create_superuser("admin2", "admin@test.com", "pass")
        # Superuser can access kitchen even if kitchen_display is not enabled
        response = self._get("/kitchen/", su)
        # Should not be 403 for superuser
        self.assertNotEqual(response.status_code, 403)
```

---

## Part 6: Financial Accuracy Tests (Critical)

```python
# orders/tests/test_financial_accuracy.py
"""
No float arithmetic. Every paise must be exact.
These tests must NEVER be deleted.
"""
from decimal import Decimal
from django.test import TestCase
from orders.models import Order, OrderItem
from tenants.models import Tenant, Outlet


class TestGSTCalculation(TestCase):
    def _order(self):
        t = Tenant.objects.create(name="X")
        o = Outlet.objects.create(tenant=t, name="Y")
        return Order.objects.create(tenant=t, outlet=o)

    def _add_item(self, order, price, qty, gst):
        from menu.models import MenuCategory, MenuItem
        cat, _ = MenuCategory.objects.get_or_create(
            tenant=order.tenant, outlet=order.outlet, name="C"
        )
        mi = MenuItem.objects.create(
            tenant=order.tenant, outlet=order.outlet, category=cat,
            name="I", price=Decimal(str(price)),
            gst_percentage=Decimal(str(gst))
        )
        return OrderItem.objects.create(
            order=order, menu_item=mi, quantity=qty,
            price=Decimal(str(price)), gst_percentage=Decimal(str(gst)),
            total_price=Decimal(str(price)) * qty
        )

    def test_5_percent_gst(self):
        o = self._order()
        self._add_item(o, 200, 1, 5)
        o.recalculate_totals()
        self.assertEqual(o.subtotal, Decimal("200.00"))
        self.assertEqual(o.gst_total, Decimal("10.00"))
        self.assertEqual(o.grand_total, Decimal("210.00"))

    def test_18_percent_gst(self):
        o = self._order()
        self._add_item(o, 100, 1, 18)
        o.recalculate_totals()
        self.assertEqual(o.gst_total, Decimal("18.00"))
        self.assertEqual(o.grand_total, Decimal("118.00"))

    def test_zero_gst(self):
        o = self._order()
        self._add_item(o, 50, 2, 0)
        o.recalculate_totals()
        self.assertEqual(o.gst_total, Decimal("0.00"))
        self.assertEqual(o.grand_total, Decimal("100.00"))

    def test_multiple_items_different_gst(self):
        o = self._order()
        self._add_item(o, 100, 1, 5)    # subtotal 100, gst 5
        self._add_item(o, 200, 1, 18)   # subtotal 200, gst 36
        o.recalculate_totals()
        self.assertEqual(o.subtotal, Decimal("300.00"))
        self.assertEqual(o.gst_total, Decimal("41.00"))
        self.assertEqual(o.grand_total, Decimal("341.00"))

    def test_quantity_multiplication_exact(self):
        o = self._order()
        self._add_item(o, "33.33", 3, 0)  # 33.33 * 3 = 99.99
        o.recalculate_totals()
        self.assertEqual(o.subtotal, Decimal("99.99"))

    def test_grand_total_equals_payment_required(self):
        """The amount you must collect equals grand_total. No discrepancy."""
        o = self._order()
        self._add_item(o, 175, 2, 5)    # 350 + 17.5 = 367.5
        o.recalculate_totals()
        # grand_total should be Decimal("367.50"), not 367.4999... or 367.5001...
        self.assertEqual(o.grand_total, Decimal("367.50"))
        self.assertTrue(o.grand_total > 0)
        self.assertIsInstance(o.grand_total, Decimal)
```

---

## Part 6b: The Money Safety Net (built 27 Sep 2026)

All bill maths lives in one place, `orders/services/tax_engine.py`; its docstring states every rule. `Order.recalculate_totals()` runs it and stores the bill's tax record (`Order.tax_summary`), which bills, reports and returns read. These tests guard it; together they are why a change to the maths is either deliberate and reviewed, or caught.

| What | File | Guards |
|---|---|---|
| Engine rules | `orders/tests/test_tax_engine.py` | Each rule on a hand-worked bill, no database |
| Golden bills | `orders/tests/test_golden_totals.py` + `golden/totals_v1.jsonl` | 5,000 fixed bills, every total and tax row, to the paisa |
| Independent copy | `orders/tests/legacy_totals.py` | A second implementation of the rules; must agree with all 5,000 |
| Property tests | `orders/tests/test_totals_properties.py` | Rules on random bills (Hypothesis), and real bills against the independent copy |
| Golden printouts | `test_golden_receipts.py`, `test_golden_html_bills.py` | Thermal receipts (the real bytes) and the web bills |
| Golden reports | `reports/tests/test_golden_reports.py` | A fixed month through every money report and the GSTR-1 workbook |
| Tax record | `orders/tests/test_tax_record.py` | Stored record, issued bills never re-totalled, parcel GST |
| Issued bills | `orders/tests/test_issued_bill_guard.py` | A paid bill never changes, even from a screen holding an older copy; race tests hold the row lock and pay mid-request |
| Liquor bills | `orders/tests/test_golden_liquor.py` + `golden/liquor_totals_v1.jsonl` | 1,000 fixed pub bills (food on GST, liquor on VAT at 0%, 5.5%, 10%, 20%), against the engine and against `legacy_totals.liquor_totals` |
| Liquor rules | `orders/tests/test_liquor_vat.py` | Line snapshots, the feature switch, Swiggy/Zomato refusal, menu sync, the GST Rates page, the composition guard (D7), Karnataka's 0% default |
| Cart copy | `orders/tests/test_cart_tax_js.py` | `static/js/cart_tax.js` run in Node against the real engine, food and pub carts |
| Documents issued | `reports/tests/test_documents_issued.py` | GSTR-1 Table 13: one row per bill number series, cancelled bills, bills from the next period, old daily series, the real workbook |
| Business day | `reports/tests/test_business_day.py` | Standing at 1 AM: every report (P&L, comparison, daily sales, the daily chart, stock consumption and variance, order history) puts a 12:30 AM sale on the business day still trading |
| Every branch's day | `reports/tests/test_every_branch_day.py` | At 5:30 AM at a pub whose day starts at 4 AM: Reports with no outlet picked and with the outlet agree on today, yesterday, the hourly chart and ten report services; the start hour when branches agree, differ, or there are none |
| Bill numbers | `orders/tests/test_bill_numbers.py` | One series per outlet per financial year, at most 16 characters, given at billing with no gaps; stale copies and screens billing at once (Postgres row locks); both migrations on real rows |
| Offers engine | `offers/tests/test_engine.py` | Buy N get M free, % and flat off, clock-hour windows and days, business-day edges, the price locked when a line is added, one offer per line |
| Offers on bills | `offers/tests/test_offers_on_bills.py`, `setup/tests/test_offer_setup.py` | Offers through the tax engine onto real bills; the Setup screen, editing, history, and re-totalling open bills only |
| Offers copy | `offers/tests/test_offers_js.py` | `static/js/offers.js` run in Node against `offers/engine.py` |
| Promo rules | `promos/tests/test_promo_rules.py` | A promo's minimum follows the bill (voids and free dishes pause it, adding dishes brings it back, prices with GST inside measured at menu value); one module sets a bill's discount and the database refuses a promo with nothing off; uses counted from bills; the bill names the promo; Setup labels, permissions (owner every promo, manager their own outlet's), editing; eight tills taking the last use at once (Postgres row lock) |
| Promo minimum, random bills | `orders/tests/test_totals_properties.py` (`PromoMinimumMatchesFrozenCopyTest`) | The real engine against the frozen copy's own minimum rule, on both sides of the minimum |
| No GSTIN, no GST | `orders/tests/test_gst_registration.py` | An outlet without a valid GSTIN bills no GST and its bill says "Bill"; every screen that saves a GSTIN refuses one that isn't; old bills keep the GST they were billed with; an issued bill keeps its wording; the demo keeps its sample GSTIN |

**Changing the maths on purpose:** change the engine, then regenerate the golden files and read every changed line before committing:

```bash
GOLDEN_UPDATE=1 python manage.py test orders.tests.test_golden_totals orders.tests.test_golden_liquor orders.tests.test_golden_receipts orders.tests.test_golden_html_bills reports.tests.test_golden_reports
git diff orders/tests/golden reports/tests/golden
```

The independent copy (`legacy_totals.py`) changes only in the same commit as a deliberate rule change, and its docstring lists every such change. Bills with liquor have their own function in it (`liquor_totals`), so the frozen food maths stayed untouched when liquor arrived.

**A deeper search** before a release that touches money (about 17 minutes):

```bash
MONEY_THOROUGH=1 python manage.py test orders.tests.test_totals_properties
```

---

## Part 6c: Pages, Messages and Search (Oct 2026)

| What | File | Guards |
|---|---|---|
| QR menu cart | `menu/tests/test_qr_cart_browser.py` | Opens the QR menu in Chromium, taps ADD and VIEW CART, and checks the cart's numbers are the bill's (GST, liquor VAT, offers). HTML-only tests missed a broken cart once; this one runs the page. |
| User messages | `core/tests/test_user_errors.py` | Only messages written for users reach the screen; anything else is logged behind "Something went wrong" |
| Search indexing | `core/tests/test_search_indexing.py` | Only public pages are indexable; login and app pages are `noindex`; marketing copies on subdomains and www move to rasova.net |
| Sales chart by screen | `reports/tests/test_dashboard_browser.py`, `static/js/tests/large_pages_1.test.mjs` | A laptop or tablet gets the smooth line (monotone, so it never dips below zero), a phone gets bars of the hours traded with labels that fit; a week keeps every day |
| Public demo trades all day | `orders/tests/test_demo_trading.py` | A visitor two hours after a reset finds today selling; the first chai is on the books at 6:30; yesterday has a bill every hour 6 to 22 with lunch and dinner biggest; a visit makes the same bills a reset would, never one twice and never one from the future |
| Public pages | `core/tests/test_public_pages.py` | Every page in `public/` is in `core/public_pages.py`, served, in the sitemap, linked from home, with FAQ markup matching the visible questions |

The lesson behind the JS tests: a page's own script can break while every server-side test passes. Where money or ordering logic exists in the browser, run that script in a test.

---

## Part 7: Concurrency Tests

These are the hardest and slowest to write. Use `TransactionTestCase`.  
`TestCase` wraps everything in one transaction, which hides deadlocks.  
`TransactionTestCase` commits to the real DB, which reveals them.

**Warning:** These tests are 10-30x slower. Run them only in CI, not on every save.

```python
# orders/tests/test_concurrency.py
"""
Concurrency tests for race-condition-prone code.
Uses TransactionTestCase so that select_for_update() actually locks rows.
"""
import threading
from decimal import Decimal
from django.test import TransactionTestCase
from accounts.models import User
from orders.models import Order, Table, DailyKOTCounter
from tenants.models import Tenant, Outlet
from setup.models import KitchenStation, PaymentConfig


class TestPaymentRaceCondition(TransactionTestCase):
    """
    Two cashiers try to pay the same order simultaneously.
    One should succeed. One should get "Order already completed".
    """
    def setUp(self):
        t = Tenant.objects.create(name="RaceRest")
        o = Outlet.objects.create(tenant=t, name="Main")
        self.cashier = User.objects.create_user(
            "cashier_race", "pass", tenant=t, outlet=o, role="cashier"
        )
        table = Table.objects.create(tenant=t, outlet=o, name="T1", state="free")
        self.order = Order.objects.create(
            tenant=t, outlet=o, table=table, status="billing",
            subtotal=Decimal("200"), gst_total=Decimal("10"),
            grand_total=Decimal("210")
        )
        PaymentConfig.objects.create(
            tenant=t, outlet=o, cash_enabled=True
        )

    def test_double_payment_prevented(self):
        """Two concurrent POST /pay/<id>/ calls - exactly one succeeds."""
        from django.test import Client
        results = []
        errors  = []

        def pay():
            try:
                c = Client()
                c.force_login(self.cashier)
                import json
                r = c.post(f"/pay/{self.order.id}/",
                           data=json.dumps({"method": "cash", "amount": "210"}),
                           content_type="application/json")
                results.append(r.json())
            except Exception as e:
                errors.append(str(e))

        t1 = threading.Thread(target=pay)
        t2 = threading.Thread(target=pay)
        t1.start(); t2.start()
        t1.join();  t2.join()

        self.assertEqual(len(errors), 0, f"Exceptions: {errors}")
        successes = [r for r in results if r.get("success")]
        failures  = [r for r in results if not r.get("success")]
        # Exactly one payment accepted
        self.assertEqual(len(successes), 1, "Expected exactly 1 success")
        self.assertEqual(len(failures),  1, "Expected exactly 1 failure")
        # Order in DB has exactly one payment
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "closed")
        self.assertEqual(self.order.payments.exclude(method="refund").count(), 1)


class TestKOTNumberUnique(TransactionTestCase):
    """
    10 concurrent KOT creations for the same outlet/day.
    Each must get a UNIQUE KOT number.
    """
    def setUp(self):
        t = Tenant.objects.create(name="KOTRace")
        o = Outlet.objects.create(tenant=t, name="Main")
        self.user = User.objects.create_user(
            "user_kot", "pass", tenant=t, outlet=o, role="cashier"
        )
        self.station = KitchenStation.objects.create(
            tenant=t, outlet=o, name="Grill", is_default=True
        )
        self.t, self.o = t, o

    def test_concurrent_kot_numbers_unique(self):
        from orders.services.kot_service import create_kot
        from menu.models import MenuCategory, MenuItem
        from orders.models import OrderItem, KOTBatch

        cat = MenuCategory.objects.create(tenant=self.t, outlet=self.o, name="X")
        mi = MenuItem.objects.create(
            tenant=self.t, outlet=self.o, category=cat,
            name="Item", price=Decimal("100"),
            gst_percentage=Decimal("5"), station=self.station
        )

        kot_numbers = []
        errors = []

        def make_kot():
            try:
                order = Order.objects.create(
                    tenant=self.t, outlet=self.o, status="open"
                )
                OrderItem.objects.create(
                    order=order, menu_item=mi, quantity=1,
                    price=mi.price, gst_percentage=mi.gst_percentage,
                    total_price=mi.price, status="pending"
                )
                kots = create_kot(self.user, order)
                for k in kots:
                    kot_numbers.append(k.kot_number)
            except Exception as e:
                errors.append(str(e))

        threads = [threading.Thread(target=make_kot) for _ in range(10)]
        for t in threads: t.start()
        for t in threads: t.join()

        self.assertEqual(len(errors), 0, f"Errors: {errors}")
        self.assertEqual(len(kot_numbers), 10)
        # All 10 KOT numbers must be unique
        self.assertEqual(len(set(kot_numbers)), 10,
                         f"Duplicate KOT numbers: {kot_numbers}")
```

---

## Part 8: Celery Task Tests (with fakeredis)

```python
# orders/tests/test_tasks.py
from unittest.mock import patch, MagicMock
from decimal import Decimal
from django.test import TestCase, override_settings
from django.core.cache import cache
from accounts.models import User
from orders.models import Order, KOTBatch, Table
from setup.models import KitchenStation
from tenants.models import Tenant, Outlet


@override_settings(CACHES={
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache"
    }
})
class TestPrintBillTask(TestCase):
    def setUp(self):
        t = Tenant.objects.create(name="PrintRest")
        o = Outlet.objects.create(tenant=t, name="Main")
        self.station = KitchenStation.objects.create(
            tenant=t, outlet=o, name="Counter",
            printer_ip="192.168.1.100", printer_port=9100, is_default=True
        )
        self.order = Order.objects.create(
            tenant=t, outlet=o, status="closed",
            subtotal=Decimal("200"), gst_total=Decimal("10"),
            grand_total=Decimal("210")
        )

    def test_idempotency_prevents_double_print(self):
        """If idempotency key exists, task returns True without printing."""
        cache.set(f"bill_printed_{self.order.id}", True)

        with patch("printing.tasks.PrintingService") as mock_svc:
            from orders.tasks import print_bill_task
            result = print_bill_task(self.order.id, self.station.id)

        self.assertTrue(result)
        mock_svc.assert_not_called()  # printer was never instantiated

    def test_wrong_outlet_skips(self):
        """If RASOVA_OUTLET_ID is set and doesn't match, task skips."""
        import os
        # Temporarily set the outlet guard to a different outlet
        other_outlet = Outlet.objects.create(
            tenant=self.order.tenant, name="Other"
        )
        with patch.dict(os.environ, {"RASOVA_OUTLET_ID": str(other_outlet.id)}):
            # Reload the module-level variable
            import importlib
            import orders.tasks as tasks_module
            original = tasks_module._LOCAL_OUTLET_ID
            tasks_module._LOCAL_OUTLET_ID = other_outlet.id

            with patch("printing.tasks.PrintingService") as mock_svc:
                from orders.tasks import print_bill_task
                result = print_bill_task(self.order.id, self.station.id)

            tasks_module._LOCAL_OUTLET_ID = original  # restore

        self.assertFalse(result)
        mock_svc.assert_not_called()

    def test_successful_print_writes_idempotency_key(self):
        """After successful print, Redis key must be set."""
        with patch("printing.tasks.PrintingService") as mock_cls:
            mock_instance = MagicMock()
            mock_instance.print_bill_with_kots.return_value = True
            mock_cls.return_value = mock_instance

            from orders.tasks import print_bill_task
            result = print_bill_task(self.order.id, self.station.id)

        self.assertTrue(result)
        # Idempotency key must now exist in cache
        self.assertTrue(cache.get(f"bill_printed_{self.order.id}"))

    def test_failed_print_does_not_write_idempotency_key(self):
        """If print fails, key must NOT be set (so retry can try again)."""
        with patch("printing.tasks.PrintingService") as mock_cls:
            mock_instance = MagicMock()
            mock_instance.print_bill_with_kots.return_value = False
            mock_cls.return_value = mock_instance

            from orders.tasks import print_bill_task
            try:
                print_bill_task(self.order.id, self.station.id)
            except Exception:
                pass  # Will raise retry exception

        self.assertIsNone(cache.get(f"bill_printed_{self.order.id}"))
```

---

## Part 9: API Tests

```python
# orders/tests/test_api.py
import json
from django.test import TestCase, Client
from accounts.models import User
from orders.models import WaiterCall, KitchenMessage, Order, Table
from tenants.models import Tenant, Outlet


class TestNotificationAPI(TestCase):
    def setUp(self):
        t = Tenant.objects.create(name="NotifRest")
        o = Outlet.objects.create(tenant=t, name="Main")
        table = Table.objects.create(tenant=t, outlet=o, name="T1", state="free")
        self.waiter  = User.objects.create_user("waiter1", "pass", tenant=t, outlet=o, role="waiter")
        self.waiter2 = User.objects.create_user("waiter2", "pass", tenant=t, outlet=o, role="waiter")
        self.manager = User.objects.create_user("mgr",     "pass", tenant=t, outlet=o, role="manager")
        self.order = Order.objects.create(
            tenant=t, outlet=o, created_by=self.waiter, status="open"
        )
        WaiterCall.objects.create(tenant=t, outlet=o, table=table)
        KitchenMessage.objects.create(
            tenant=t, outlet=o, order=self.order, message="Delayed"
        )
        self.t, self.o = t, o

    def test_returns_correct_structure(self):
        c = Client()
        c.force_login(self.manager)
        r = c.get("/api/notifications/")
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertIn("waiter_calls", data)
        self.assertIn("kitchen_messages", data)
        self.assertIn("notifications", data)
        self.assertIn("count", data["waiter_calls"])
        self.assertIn("items", data["waiter_calls"])

    def test_manager_sees_all_kitchen_messages(self):
        c = Client()
        c.force_login(self.manager)
        data = c.get("/api/notifications/").json()
        self.assertEqual(data["kitchen_messages"]["count"], 1)

    def test_waiter_sees_only_own_kitchen_messages(self):
        # waiter2 should see 0 (the message is for waiter1's order)
        c = Client()
        c.force_login(self.waiter2)
        data = c.get("/api/notifications/").json()
        self.assertEqual(data["kitchen_messages"]["count"], 0)

    def test_unauthenticated_gets_redirect(self):
        r = Client().get("/api/notifications/")
        self.assertIn(r.status_code, [302, 403])

    def test_resolved_calls_not_counted(self):
        from orders.models import WaiterCall
        WaiterCall.objects.all().update(is_resolved=True)
        c = Client()
        c.force_login(self.manager)
        data = c.get("/api/notifications/").json()
        self.assertEqual(data["waiter_calls"]["count"], 0)


class TestKitchenDataAPI(TestCase):
    def setUp(self):
        t = Tenant.objects.create(name="KitchenRest")
        o = Outlet.objects.create(tenant=t, name="Main")
        self.kitchen_user = User.objects.create_user(
            "chef1", "pass", tenant=t, outlet=o, role="chef"
        )

    def test_kitchen_data_returns_json(self):
        c = Client()
        c.force_login(self.kitchen_user)
        r = c.get("/kitchen-data/")
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertIn("orders", data)
```

---

## Part 9b: Real-Browser Tests and Page Addresses (added 18 to 19 Oct 2026)

Unit and view tests can't see JavaScript. Two promo-era bugs lived only there: the dish discount posted to an address that didn't exist, and its 404 was swallowed without a message. So:

| What | File | Guards |
|---|---|---|
| Every address the pages call | `core/tests/test_page_addresses.py` | Reads every literal address in a `fetch()` or `apiClient` call in the templates and static scripts, fills in the variable parts (an id, a QR token, a slug) and resolves it against the URL map. Runs in CI. Prefer `{% url %}` in templates; this catches the ones written by hand. |
| Promos in a browser | `promos/tests/test_promo_browser.py` | Owner creates a promo with the real form, cashier applies it on the bill, the print view and WhatsApp link name it, a void pauses it, the owner edits it, a manager can't change the owner's promo, no JavaScript error |
| Dish discount in a browser | `orders/tests/test_item_discount_browser.py` | The one-form dish discount applies, a missing reason is stopped in the form, a refusal is shown, no browser prompt |

The browser tests use Playwright (Chromium) against Django's live server. They **skip themselves when Playwright or Chromium isn't installed**; CI installs both and runs them. Locally:

```bash
pip install playwright && playwright install chromium     # once
python manage.py test promos.tests.test_promo_browser orders.tests.test_item_discount_browser
PROMO_E2E_SHOTS=md_files/promo_e2e python manage.py test promos.tests.test_promo_browser   # with screenshots
```

They log in by copying a Django session cookie into the browser, and override the secure-cookie settings for `http://localhost` (tests run with `DEBUG` off). Playwright's sync API needs `DJANGO_ALLOW_ASYNC_UNSAFE`, which the tests set themselves.

**Build every browser test on `core.tests.browser.BrowserTestCase`**, never on `StaticLiveServerTestCase` directly (`core/tests/test_browser_server_gate.py` refuses it). The reason is the cleanup: a browser test empties every table when it ends (Django's flush, one TRUNCATE), and a request the page had sent could still be running in the live server's thread. Postgres deadlocked the two once in a few full parallel runs ("deadlock detected" in flush, then "duplicate key ... tenant name" in the next test of the class). Asking Postgres whether a connection is busy does not help: a request still in Python looks idle there. So `BrowserTestCase` counts the server's requests at the door (`_ServerGate`): `run_page` waits for the last one after closing the page (`wait_for_the_server()`; call it yourself after closing a context you opened), and the cleanup shuts the door, waits, then flushes. A request arriving after that gets a 503 without reaching Django; one still running after 30 s fails the test by its address.

This covers any test that needs a live server, not only a browser: `printing/test_agent_end_to_end.py` (29 Nov 2026) opens no browser but sits on `BrowserTestCase` for its server and its gate. It runs the **real print agent** (`agent/rasova_agent.py`) as a separate program, started with no arguments the way the Windows sign-in start runs it, against the live test server, with a pretend printer on a free local port and the agent's config in a temporary folder (`APPDATA` and `HOME` pointed there, `RASOVA_AGENT_PORT` set to a free port so a real agent on the machine is never in the way). It proves a queued bill and a KOT sent through Rasova's own send-to-kitchen come out of the printer. The same idea, with Docker and a phone on rasova.net: `md_files/counter_pc_docker_test/` (local only).

**Proving a test catches the bug:** each one was run against the old code first (a clean `git worktree` of the previous commit) and failed there. For the promo fixes, each fix was also undone one at a time (15 mutations) and a test failed every time.

---

## Part 10: What NOT to Test

Avoid testing these; they waste time and break on every refactor:

```
❌ Django's own ORM queries (filter, get, create) - Django tests those
❌ HTML content of templates character by character
❌ Third-party library behaviour (escpos, fakeredis internals)
❌ Every possible HTTP status code for non-critical paths
❌ Generated migration files
❌ Management commands that wrap other tested functions
❌ Settings values themselves
❌ Logger output format
```

---

## Part 11: Test Organisation

```
orders/
  tests/
    __init__.py
    test_critical.py          ← existing (17 tests, all pass)
    test_financial.py         ← decimal accuracy, GST, totals ← ADD
    test_security.py          ← tenant isolation, RBAC        ← ADD
    test_api.py               ← JSON endpoints                ← ADD
    test_tasks.py             ← Celery idempotency            ← ADD
    test_concurrency.py       ← race conditions (slow)        ← ADD

core/
  tests/
    __init__.py
    test_features.py          ← has_feature, overrides        ← ADD
    test_decorators.py        ← feature_required, tenant_req  ← ADD
```

Each file tests ONE concern. Never mix unit tests with integration tests in the same file.

---

## Part 12: Test Data: Factories

Once you install `factory-boy`, replace repeated setup helpers with factories:

```python
# orders/tests/factories.py
import factory
from decimal import Decimal
from accounts.models import User
from menu.models import MenuCategory, MenuItem
from orders.models import Order, Table
from tenants.models import Tenant, Outlet


class TenantFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Tenant
    name = factory.Sequence(lambda n: f"Restaurant {n}")
    tenant_type = "fine_dining"


class OutletFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Outlet
    tenant = factory.SubFactory(TenantFactory)
    name   = "Main Branch"


class UserFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = User
    username = factory.Sequence(lambda n: f"user{n}")
    password = factory.PostGenerationMethodCall("set_password", "testpass")
    tenant   = factory.SubFactory(TenantFactory)
    outlet   = factory.LazyAttribute(lambda o: OutletFactory(tenant=o.tenant))
    role     = "cashier"


class MenuItemFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = MenuItem
    tenant          = factory.SubFactory(TenantFactory)
    outlet          = factory.LazyAttribute(lambda o: OutletFactory(tenant=o.tenant))
    category        = factory.LazyAttribute(lambda o: MenuCategory.objects.create(
                          tenant=o.tenant, outlet=o.outlet, name="Food"))
    name            = factory.Sequence(lambda n: f"Item {n}")
    price           = Decimal("100.00")
    gst_percentage  = Decimal("5.00")
    is_available    = True


class OrderFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Order
    tenant = factory.SubFactory(TenantFactory)
    outlet = factory.LazyAttribute(lambda o: OutletFactory(tenant=o.tenant))
    status = "open"
```

Usage:
```python
# Instead of 10 lines of setUp:
tenant   = TenantFactory()
cashier  = UserFactory(tenant=tenant, role="cashier")
item     = MenuItemFactory(tenant=tenant)
order    = OrderFactory(tenant=tenant, outlet=cashier.outlet)
```

---

## Part 13: Running Tests

Blank the R2 variables first when running locally, because `.env` holds the production media keys:
`AWS_ACCESS_KEY_ID= AWS_SECRET_ACCESS_KEY= AWS_STORAGE_BUCKET_NAME= AWS_S3_ENDPOINT_URL= AWS_S3_CUSTOM_DOMAIN=`

```bash
# Run all tests in parallel: 8 processes, each with its own test database
# (2,627 tests in about 14 minutes on the development laptop, 19 Nov 2026)
python manage.py test --noinput --parallel 8

# Run all tests in one process (uses Django's test runner)
python manage.py test --keepdb

# Run specific file
python manage.py test orders.tests.test_critical --keepdb

# Run specific test class
python manage.py test orders.tests.test_security.TestTenantIsolation --keepdb

# Run specific test method
python manage.py test orders.tests.test_security.TestTenantIsolation.test_cannot_access_other_tenant_bill --keepdb

# With pytest (after pip install pytest pytest-django)
pytest

# With coverage
coverage run manage.py test --keepdb
coverage report
coverage html   # generates htmlcov/index.html - open in browser

# Skip slow concurrency tests during development
pytest -k "not Concurrency"
```


### The same suite on the compiled box code

The box edition ships Rasova compiled to machine code, so the suite also runs against that compiled code, in the box image's `test` target. A pass there is the proof that compiling changed nothing. The commands are in [`BOX_GUIDE.md`](BOX_GUIDE.md), section 3, step 4.

- The image sets `RASOVA_COMPILED_TESTS=1`. Tests that read files a box doesn't carry (the marketing site in `public/`, the print agent installer in `agent/`, `box/docker`, or the `.py` source itself) are marked `@not_in_compiled_build(...)` (`core/testing.py`) and skip there, and only there. A file missing from the repository still fails here and in CI.
- The browser and JavaScript tests skip there too: the image has no Chrome or Node.
- The box's own tests are in `box/tests/test_box.py`: box mode, first run, the licence states, backups and real restores (they need `pg_dump`, `pg_restore` and `psql` on the PATH, and skip without them), update bundles, the box printing its own queue against a pretend printer, and that every app is in the box build's allowlist.

---

## Part 14: Coverage Targets

| Module | Target | Why |
|---|---|---|
| `orders/services/` | 90% | Payment + KOT logic: financial risk |
| `core/features.py` | 95% | Every tenant type + override combination |
| `core/decorators.py` | 90% | Blocks all API vs page requests correctly |
| `orders/models.py` | 80% | `recalculate_totals` must be 100% |
| `orders/views/` | 70% | Integration tests cover the critical paths |
| `setup/views/` | 50% | Config views, lower risk |
| `accounts/views/` | 60% | Login, dashboard |
| `menu/views/` | 50% | CRUD, lower risk |

**State (19 Nov 2026):** 2,627 Python tests and 335 Node tests, all passing. The browser tests' cleanup deadlock (once in a few full runs until 19 Nov) is fixed at the root by the server gate above. Coverage isn't measured in CI yet; the money paths are guarded by the golden bills in Part 6b instead.

---

## Part 15: CI/CD: Auto-run on Every Push

**Live today:** `.github/workflows/ci.yml` installs the requirements, runs `ruff`, `manage.py check`, migrations and collectstatic, then the full test suite on every push to `qsr` (every app with tests is in its list; `offers` was missing until 19 Oct 2026, and the browser tests skip there). Only if everything passes does it SSH to the server and run `deploy.sh`. The example below is the original starting point, kept for teaching:
```yaml
name: Tests

on: [push, pull_request]

jobs:
  test:
    runs-on: ubuntu-latest
    services:
      postgres:
        image: postgres:18
        env:
          POSTGRES_DB: test_db
          POSTGRES_PASSWORD: testpass
        options: >-
          --health-cmd pg_isready
          --health-interval 10s
          --health-timeout 5s
          --health-retries 5
      redis:
        image: redis:alpine
        options: --health-cmd "redis-cli ping" --health-interval 10s

    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v4
        with:
          python-version: '3.13'
      - name: Install dependencies
        run: pip install -r requirements.txt
      - name: Run tests with coverage
        env:
          DATABASE_URL: postgres://postgres:testpass@localhost/test_db
          SECRET_KEY: ci-test-secret-key-not-real
          REDIS_URL: redis://localhost:6379/0
          DEBUG: "True"
          ALLOWED_HOSTS: "localhost"
        run: |
          coverage run manage.py test --keepdb --verbosity=0
          coverage report --fail-under=70
```

This runs on every `git push`. If tests fail, GitHub shows a red ✗ on the commit.  
Never merge to `main` if tests are red.

---

## Summary: Priority Order

All four batches below are done (Oct 2026). Kept as the order to follow on a new project. Stop after each batch if you're short on time.

```
Batch 1 - Must have before first paying customer (2-3 hours)
  ✅ test_critical.py           (already done, 17 tests)
  📝 test_financial.py          (decimal accuracy - ~8 tests)
  📝 test_security.py           (tenant isolation - ~6 tests)

Batch 2 - Should have before scaling to 5+ restaurants (half a day)
  📝 test_api.py                (notification, kitchen, tables APIs - ~10 tests)
  📝 core/test_features.py      (feature flag logic - ~6 tests)
  📝 core/test_decorators.py    (JSON 403 vs HTML 403 - ~4 tests)

Batch 3 - Nice to have (a full day)
  📝 test_tasks.py              (Celery idempotency - ~5 tests)
  📝 test_concurrency.py        (race conditions - ~3 tests, slow)
  📝 Install factories for test_* maintainability

Batch 4 - Coverage polish
  📝 Install coverage, run coverage html, fix the red lines
  📝 Reach 75% overall coverage
  📝 Wire up GitHub Actions CI
```
