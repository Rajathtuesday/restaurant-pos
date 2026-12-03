/*
 * Clear on the billing screen: ask before an order's dishes are thrown away.
 *
 * Why (2 Dec 2026): Clear sits beside Bill, and one tap emptied the whole
 * order with no question and no undo (two outside reviews of the demo
 * pointed at it). It asks when there is something to lose; an empty cart
 * has nothing to lose and clears without a question. The dishes are only on
 * this screen: nothing in the cart has gone to the kitchen yet.
 *
 * True when the cart was emptied.
 */
export async function clearCart(cart, ui) {
  if (cart.isEmpty()) return false;
  const n = cart.count;
  const answer = await ui.confirm(
    "Clear this order?",
    n === 1 ? "The dish comes off this order." : `All ${n} dishes come off this order.`,
    "Clear",
  );
  if (!answer || !answer.isConfirmed) return false;
  cart.clear();
  return true;
}
