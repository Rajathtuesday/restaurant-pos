# Parcel Charge: How It Works (ELI5 + Micro Details)

---

## 1. The rule (since 30 November 2026)

A dish is **packed** when the cashier ticks **Pack as Takeaway** on it (`OrderItem.is_takeaway`), or when the
whole order is packed with the **Parcel** button (`Order.packed`; dishes added later are packed too). Every
packed dish pays its packing:

- a dish with its own parcel charge (`MenuItem.parcel_charge`, set on the Menu page): that, for each one;
- any other dish: the outlet's charge (`Outlet.parcel_charge_amount`) for each one when the outlet charges per
  item (`parcel_charge_per_item`), or, when it charges once per order, that charge **once** for all of them.

Five dishes eaten in and one packed, at Rs 20 a dish: Rs 20. (Before 30 Nov: Pack as Takeaway charged nothing,
and the button charged all six, Rs 120.)

## 2. Where the data lives

- **`OrderItem.parcel_each`**: the packing charge for one of the dish, **locked when it is packed** (0 when the
  outlet's once-per-order charge covers it; empty when not packed). A later change to the settings never changes it.
- **`Order.parcel_flat`**: the outlet's once-per-order charge, locked when the first dish it covers is packed.
- **`Order.parcel_surcharge`**: the order's charge. `Order.recalculate_totals()` works it out from the live
  packed dishes every time the bill is totalled (`orders/services/parcel.py`, `price_packing`), so it rises when
  a packed dish is added and falls when one is voided, whichever screen added it.
- **`Order.parcel_fixed`**: the charge was given as one amount and is kept as it is: bills from before
  30 Nov 2026 (migration `orders/0075` marks every order that had a charge) and amounts a test or an import sets.
  Pressing the Parcel button again on such an open order works it out from the dishes from then on.

`toggle_parcel` (the button) flips `Order.packed` and re-totals the bill. Taking the whole order's packing off a
printed bill needs a manager's PIN, as any change that lowers it. The billing screen shows the row and the button
when the outlet charges one or a dish has its own (`parcel.offered`); its cart shows what its own dishes add, by
the same rule (`static/js/billing/parcel.js`, held equal by `orders/tests/test_parcel_parity.py`).

## 2c. What the kitchen sees (since 1 December 2026)

The charge is money; what goes out packed is the kitchen's question, with one more case: an
order that leaves by its nature (`takeaway`, `web` and every app in `Order.OPERATOR_SOURCES`)
is packed whatever the bill charges (an app charges its own packing). `orders/services/parcel.py`
answers it once (`order_goes_packed`, `dish_goes_packed`, `parcel_banner`), and every KOT, the
kitchen screen and every list of an order's dishes read it:

```
        KOT #12                         KOT #13
TBL:T4  [Kitchen]                 *** PARCEL - ZOMATO ***
-----------------------------     TBL:Walk-in  [Kitchen]
2x [V] Paneer Tikka               -----------------------------
1x [V] French Fries               1x [N] Copper Burger
   >> PARCEL <<
```

> Sections 3 onwards describe the button-only design before 30 Nov 2026, kept for its history.

---

## 2b. GST on the parcel charge (since 27 Sep 2026)

Packing is part of the restaurant service, so the parcel charge carries GST like the food.

- **`Outlet.parcel_gst_rate`** (Outlet Settings, next to the parcel charge; default 5%): the rate.
- **`Order.parcel_gst_rate`**: `toggle_parcel` copies the outlet's rate onto the order when the charge is turned ON, and clears it when turned OFF. A later change to the setting never changes a bill already made. Orders from before 27 Sep 2026 have no rate, so their parcel charge stays untaxed even if re-totalled.
- **The maths** is the tax engine's (`orders/services/tax_engine.py`): the parcel is a *charge line*, never discounted, taxed at its own rate and rounded on its own, so it never moves the food's figures.
  - Prices exclude GST: the GST is added on top. ₹10 parcel at 5% → ₹10.50.
  - Prices include GST: the GST is inside the charge. ₹10 parcel holds ₹0.48; the guest still pays ₹10.
  - Composition scheme: no GST at all.
- The parcel's GST is part of `gst_total`, sits in the tax record's row for its rate (so GSTR-1 includes it), and is readable as `order.parcel_tax`. `toggle_parcel` returns it as `parcel_gst`.
- The carts show the same figure before the order exists (`static/js/cart_tax.js`).

---

## 3. The bill template

`orders/templates/orders/bill.html` has this block:

```django
{% if order.parcel_surcharge %}
  <tr><td>Parcel Charge</td><td>₹{{ order.parcel_surcharge }}</td></tr>
{% endif %}
```

The bill reads directly from `Order.parcel_surcharge`.  
If that field is 0, the row is invisible. If it's 25, it shows ₹25. Nothing fancy, just the database value.

---

## 4. Client-side state

The browser tracks two things:

```javascript
let _parcelOn = false;             // does the USER want parcel?
const _parcelAmount = 5;           // unit price from outlet settings (read-only)
```

`_parcelOn` is purely the user's **intent**. It has no idea what the server actually has.

---

## 5. User presses the parcel button (`toggleParcel`)

**Case A: no order exists yet** (user hasn't dispatched anything):
```
_parcelOn flips (false → true or true → false)
UI updates (button turns gold, row appears)
Server is NOT called
```
The server doesn't know parcel is wanted. It will be told later.

**Case B: order already exists:**
```
Calls toggle-parcel on the server
Server flips the actual parcel_surcharge
Server returns { parcel_on: true/false, parcel_amount: 25, grand_total: 225 }
_parcelOn = d.parcel_on              ← follows server truth
_parcelAppliedToOrder = orderId      ← remembers which order has it applied
UI updates with real rupee amount
```

---

## 6. User presses Dispatch (`sendToKitchen`)

**Step by step:**

```
Step 1: POST /create-order
        → returns { order_id: 7 }
        (If table 3 already has an open order, returns the same order_id: 7)
        (If new table/takeaway, returns a fresh order_id: 8)

Step 2 (FIXED):
        needsParcel = _parcelOn
                      && _parcelAmount > 0
                      && _parcelAppliedToOrder !== d.order_id

        if (needsParcel):
            POST /toggle-parcel/7/   ← only fired when not already applied

Step 3: POST /send-to-kitchen/7/

Step 4: on full success:
        if (needsParcel) _parcelAppliedToOrder = d.order_id
```

---

## 7. The Bug (what was broken before the fix)

Timeline with dine-in, user dispatches twice:

| Event | `_parcelOn` | Server `parcel_surcharge` | Result |
|---|---|---|---|
| User taps "Add Parcel" (no order) | `true` | `0` | UI flip only |
| **Dispatch #1** | `true` | `0 → 25` | toggle called → **ON** ✓ |
| User adds 2 more items | `true` | `25` | still on |
| **Dispatch #2** | `true` | `25 → 0` | toggle called again → **OFF** ✗ |

`create-order` returns `order_id: 7` both times (same open table order).  
The toggle was called both times.  
Server sees 25 > 0 on the second call and resets it to 0.  
Bill shows no parcel charge.

---

## 8. The Fix

Added one tracking variable:

```javascript
let _parcelAppliedToOrder = null;  // order_id that parcel is currently applied to on the server
```

### How it's updated

| Where | What happens |
|---|---|
| `toggleParcel()`: server call succeeds | `_parcelAppliedToOrder = parcel_on ? orderId : null` |
| `sendToKitchen()`: full dispatch succeeds | `if (needsParcel) _parcelAppliedToOrder = d.order_id` |
| App loads / no order | stays `null` |

### Same timeline after the fix

| Event | `_parcelOn` | `_parcelAppliedToOrder` | Server `parcel_surcharge` |
|---|---|---|---|
| User taps "Add Parcel" (no order) | `true` | `null` | `0` |
| **Dispatch #1** → order_id=7, `null !== 7` → fires toggle | `true` | `7` | `0 → 25` ✓ |
| User adds 2 more items | `true` | `7` | `25` |
| **Dispatch #2** → order_id=7, `7 !== 7` is false → **skips** toggle | `true` | `7` | `25` (untouched) ✓ |
| User taps "Remove Parcel" | `false` | `null` | `25 → 0` |
| **Dispatch #3** → order_id=7, `null !== 7` → fires toggle | `true` | `7` | `0 → 25` ✓ |

`_parcelAppliedToOrder` acts as memory: *"I already told order 7 about parcel, don't tell it again."*  
If the user manually removes parcel, it resets to `null`, so the next dispatch re-applies it.  
If a brand new order is created (order_id=8), the old value `7` doesn't match, so parcel is applied to the new order correctly.

---

## 9. Files involved

| File | Role |
|---|---|
| `tenants/models.py`: `Outlet.parcel_charge_amount` | Unit price setting |
| `tenants/models.py`: `Outlet.parcel_charge_per_item` | Flat vs. per-item mode |
| `orders/models.py`: `Order.parcel_surcharge` | Actual charge stored on order |
| `tenants/models.py`: `Outlet.parcel_gst_rate` | GST rate on the parcel charge (default 5%) |
| `orders/models.py`: `Order.parcel_gst_rate` | The rate copied onto the bill when parcel is turned on |
| `orders/services/tax_engine.py` | The parcel charge's GST, with the rest of the bill's tax |
| `orders/views/order_actions.py`: `toggle_parcel` | Server flip-flop view |
| `orders/templates/orders/bill.html` | Displays parcel row if > 0 |
| `orders/templates/orders/billing.html` | JS state + dispatch logic (the fix is here) |
