/*
 * The one mark for a dish that leaves packed, on every list of an order's
 * dishes the staff see: billing's Active tab, the running order page, the
 * live orders board and the kitchen screen.
 *
 * The server decides what leaves packed (orders/services/parcel.py): each
 * dish carries `parcel`, and a kitchen ticket whose every dish is packed
 * carries its banner ("PARCEL", "PARCEL - ZOMATO"). This only draws them, so
 * no screen keeps a rule of its own. The printed KOT says the same words.
 */
import { esc } from "../order_edit.js";

export const PARCEL = "Parcel";

/* The mark beside a packed dish's name; nothing for any other dish. */
export function parcelTag(item) {
  return item && item.parcel === true ? `<span class="parcel-tag">${PARCEL}</span>` : "";
}

/* The banner on a ticket whose every dish leaves packed. */
export function parcelBanner(text) {
  return text ? `<div class="parcel-banner">${esc(text)}</div>` : "";
}
