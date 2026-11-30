/*
 * The parcel charge on a billing screen.
 *
 * The server's rule (orders/services/parcel.py, held equal to this copy by
 * orders/tests/test_parcel_parity.py): a dish is packed when it is ticked
 * "Pack as Takeaway" or the whole order is packed (the Parcel button), and
 * every packed dish pays its packing: its own parcel charge when it has one,
 * else the outlet's rate per item, or, when the outlet charges once per
 * order, that charge once for all such dishes together.
 *
 * The cart shows what its own dishes add to the bill, the way its subtotal
 * is its own dishes: on a new order that is the whole charge, on an order
 * that exists it is what the dishes being added bring. The server owns the
 * charge on an order that exists and says what it is (parcel_amount, kept as
 * `amount`), whether the whole order is packed (parcel_on: the button) and
 * whether the once-per-order charge is already in it (parcel_flat_paid, so a
 * newly packed dish does not bring it twice). Before the order exists the
 * button is a wish the screen remembers, applied to the new order right
 * after it is created, once. (Until 30 Nov 2026 the cart showed the order's
 * whole charge: after a dispatch an empty cart read "Total ₹12".)
 */
import { withId } from "./urls.js";

export function createParcel({ rate = 0, perItem = false, api, toggleUrl, onChange = () => {} }) {
  const outletRate = Number(rate) || 0;
  const state = { on: false, appliedTo: null, serverAmount: 0, flatPaid: false };

  /* One dish's packing charge: its own, else the outlet's per item, else 0
     (the outlet's once-per-order charge covers it). */
  function unit(item) {
    const own = Number(item.parcel_charge) || 0;
    if (own > 0) return own;
    return perItem ? outletRate : 0;
  }

  /* What these cart dishes add to the order's charge once sent. */
  function added(items) {
    const packed = items.filter((i) => state.on || i.is_takeaway);
    let total = packed.reduce((sum, i) => sum + unit(i) * i.quantity, 0);
    const flat = perItem ? 0 : outletRate;
    if (flat > 0 && !state.flatPaid && packed.some((i) => unit(i) === 0 && i.quantity > 0)) total += flat;
    return total;
  }

  function fromServer(on, orderId, amount, flatPaid) {
    state.on = !!on;
    state.appliedTo = state.on ? orderId : null;
    state.serverAmount = Number(amount) || 0;
    state.flatPaid = !!flatPaid;
  }

  return {
    /* The whole order packed: the button's state. */
    get on() {
      return state.on;
    },
    /* The outlet's rate, as the button offers it. */
    get rate() {
      return outletRate;
    },
    /* The order's whole charge, as the server last said. */
    get amount() {
      return state.serverAmount;
    },

    /* The charge these cart dishes add, to show with them. */
    chargeFor(items = []) {
      return added(items);
    },

    async toggle(orderId) {
      if (!orderId) {
        state.on = !state.on;
        state.appliedTo = null;
        onChange();
        return true;
      }
      try {
        const d = await api.post(withId(toggleUrl, orderId), {});
        fromServer(d.parcel_on, orderId, d.parcel_amount, d.parcel_flat_paid);
        onChange();
        return true;
      } catch (shown) {
        return false; // api showed the error
      }
    },

    /* What the server says about an order the screen just loaded. */
    syncFrom(order) {
      if (order && order.order_id) {
        fromServer(order.parcel_on, order.order_id, order.parcel_amount, order.parcel_flat_paid);
      } else {
        // No open order here: a wish from another table must not carry over.
        fromServer(false, null, 0, false);
      }
      onChange();
    },

    /* A wish made before the order existed, applied to the new order. */
    async applyTo(orderId, { fetchFn, csrf }) {
      if (!state.on || state.appliedTo === orderId) return;
      try {
        const r = await fetchFn(withId(toggleUrl, orderId), { method: "POST", headers: { "X-CSRFToken": csrf() } });
        if (!r.ok) return;
        const d = await r.json().catch(() => null);
        state.appliedTo = orderId;
        if (d && d.parcel_amount != null) {
          state.serverAmount = Number(d.parcel_amount) || 0;
          state.flatPaid = !!d.parcel_flat_paid;
        }
        onChange();
      } catch (orderExistsAnyway) {
        /* the order is created; the charge can be toggled from the bill */
      }
    },
  };
}
