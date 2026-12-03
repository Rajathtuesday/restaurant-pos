/*
 * Clear on the billing screen asks before it empties an order (2 Dec 2026).
 *
 * Why: two outside reviews of the demo pointed at the cart's Clear button,
 * right beside Bill: one tap threw away every dish on the order, with no
 * question and no undo. Now it asks when there is something to lose; an
 * empty cart clears without a question.
 */
import assert from "node:assert/strict";
import { test } from "node:test";

import { createCart } from "../billing/cart.js";
import { clearCart } from "../billing/clear.js";

const dish = (id, name, quantity = 1) => ({ id, name, price: 100, quantity, modifiers: [] });

function askingUi(answer) {
  const asked = [];
  return {
    asked,
    confirm: async (title, text, confirmText) => {
      asked.push({ title, text, confirmText });
      return { isConfirmed: answer };
    },
  };
}

function cartOf(...dishes) {
  const cart = createCart();
  dishes.forEach((d) => { for (let i = 0; i < d.quantity; i += 1) cart.add({ ...d, quantity: 1 }); });
  return cart;
}

test("Clear asks first, and No keeps every dish", async () => {
  const cart = cartOf(dish(1, "Masala Peanuts", 2), dish(2, "Paneer Tikka"));
  const ui = askingUi(false);
  assert.equal(await clearCart(cart, ui), false);
  assert.equal(cart.count, 3);
  assert.deepEqual(ui.asked.map((a) => a.title), ["Clear this order?"]);
  assert.match(ui.asked[0].text, /All 3 dishes come off this order/);
  assert.equal(ui.asked[0].confirmText, "Clear");
});

test("Yes empties the cart", async () => {
  const cart = cartOf(dish(1, "Masala Peanuts"));
  const ui = askingUi(true);
  assert.equal(await clearCart(cart, ui), true);
  assert.equal(cart.isEmpty(), true);
  assert.match(ui.asked[0].text, /The dish comes off this order/);
});

test("an empty cart is cleared without a question", async () => {
  const cart = createCart();
  const ui = askingUi(true);
  assert.equal(await clearCart(cart, ui), false);
  assert.deepEqual(ui.asked, []);
});

test("a dialog that closes without an answer keeps the order", async () => {
  const cart = cartOf(dish(1, "Masala Peanuts"));
  const ui = { confirm: async () => undefined };
  assert.equal(await clearCart(cart, ui), false);
  assert.equal(cart.count, 1);
});
