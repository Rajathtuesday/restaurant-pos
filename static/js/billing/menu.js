/*
 * The menu side of a billing screen: the category list, the search box,
 * the dish sheet with its options (modifiers), and the badges of the
 * one-tap adds (the token counter's tap, the dine-in screen's +).
 *
 * The page carries every dish's options (page_data.options, from
 * menu/services/dish_options.py screen_options): { groups: {id: group},
 * dishes: {dish id: [group id, ...]} }. The sheet shows them as it opens,
 * with no request, so offline too; a dish with options must open the
 * sheet. A required group is kept here as the server keeps it: the sheet
 * names the group still to pick.
 */
import { rupees } from "../core/money.js";
import { esc } from "../order_edit.js";

const NO_OPTIONS = { groups: {}, dishes: {} };

export function createMenu({ doc = document, options = NO_OPTIONS, win = globalThis }) {
  let selected = null;
  let modal = null;
  let opening = false;          // the sheet is still sliding in
  let closeWhenOpen = false;

  const el = (id) => doc.getElementById(id);

  /* ---- categories ------------------------------------------------------- */

  function activateCategory(item) {
    doc.querySelectorAll(".category-item").forEach((i) => i.classList.remove("active"));
    if (!item) return;
    // The desktop list and the phone strip hold the same categories in the
    // same order: light up the same position in both.
    const idx = Array.from(item.parentNode.children).indexOf(item);
    [".category-sidebar .category-item", ".mobile-category-nav .category-item"].forEach((sel) => {
      const items = doc.querySelectorAll(sel);
      if (items[idx]) items[idx].classList.add("active");
    });
  }

  // How far down the screen something pinned at the top reaches: a header
  // or a category strip that stays put while the page scrolls under it.
  // Nothing, when it scrolls away with the page (the header on a phone held
  // sideways, billing.css; the dine-in screen's category strip).
  function pinnedBottom(selector) {
    const node = doc.querySelector(selector);
    if (!node) return 0;
    const style = win.getComputedStyle(node);
    if (style.position !== "sticky" && style.position !== "fixed") return 0;
    return (parseFloat(style.top) || 0) + node.offsetHeight;
  }

  function scrollToCategory(targetId, item) {
    activateCategory(item);
    const target = el(targetId);
    if (!target) return;
    if (win.innerWidth < 992) {
      // On a phone the page itself scrolls (both order screens).
      const pinned = Math.max(pinnedBottom(".pos-header"), pinnedBottom(".mobile-category-nav"));
      const top = target.getBoundingClientRect().top + win.scrollY - pinned - 12;
      win.scrollTo({ top, behavior: "smooth" });
    } else {
      const area = doc.querySelector(".menu-area");
      const top = target.getBoundingClientRect().top - area.getBoundingClientRect().top + area.scrollTop - 24;
      area.scrollTo({ top, behavior: "smooth" });
    }
  }

  function activateFirstCategory() {
    const first = doc.querySelector(".category-sidebar .category-item") || doc.querySelector(".mobile-category-nav .category-item");
    if (first) activateCategory(first);
  }

  /* ---- search ---------------------------------------------------------- */

  function filter(text) {
    const t = (text || "").toLowerCase().trim();
    doc.querySelectorAll("h3.menu-section-title").forEach((header) => {
      const row = header.nextElementSibling;
      if (!row) return;
      let anyVisible = false;
      row.querySelectorAll(".menu-item-searchable").forEach((card) => {
        const name = card.querySelector(".item-name");
        const matches = !t || (name && name.textContent.toLowerCase().includes(t));
        card.style.display = matches ? "" : "none";
        if (matches) anyVisible = true;
      });
      header.style.display = anyVisible || !t ? "" : "none";
      row.style.display = anyVisible || !t ? "" : "none";
    });
  }

  /* ---- the item sheet -------------------------------------------------- */

  function dishFrom(card) {
    const d = card.dataset;
    return {
      id: Number(d.id),
      name: d.name,
      price: Number(d.price),
      gst_percentage: Number(d.gst) || 0,
      is_veg: d.veg !== "0",
      parcel_charge: Number(d.parcel) || 0,
    };
  }

  /* The groups a dish offers, in the order the sheet shows them. */
  function groupsOf(id) {
    return (options.dishes[id] || []).map((groupId) => options.groups[groupId]).filter(Boolean);
  }

  /* A dish with options opens its sheet; any other can be added at once. */
  const hasOptions = (id) => groupsOf(id).length > 0;

  /* A dish with nothing to pick shows nothing here (it said "No modifiers
     available." on every plain dish until 4 Dec 2026). */
  function modifierHtml(groups) {
    if (!groups || !groups.length) return "";
    return groups.map((g) => {
      const type = g.max_select === 1 ? "radio" : "checkbox";
      const inputName = "mod_" + String(g.group_name).replace(/\s+/g, "");
      const hint = g.max_select === 1 ? "Pick 1" : `Pick up to ${esc(g.max_select)}`;
      const inputs = g.modifiers.map((m) => `
        <div class="form-check">
          <input class="form-check-input modifier-check" type="${type}" name="${esc(inputName)}" value="${esc(m.name)}"
                 data-price="${esc(m.price)}" data-group="${esc(g.group_name)}" data-max="${esc(g.max_select)}" id="mod_${esc(m.id)}" data-action="modifier.limit">
          <label class="form-check-label d-flex justify-content-between w-100" for="mod_${esc(m.id)}">
            <span>${esc(m.name)}</span>${Number(m.price) > 0 ? `<span class="text-muted">+${esc(rupees(m.price))}</span>` : ""}
          </label>
        </div>`).join("");
      return `<div class="mb-3 modifier-group" data-group="${esc(g.group_name)}" data-max="${esc(g.max_select)}" data-required="${g.is_required ? "1" : "0"}">
        <label class="form-label fw-bold text-uppercase modifier-group-label">
          ${esc(g.group_name)} ${g.is_required ? '<span class="text-danger">*</span>' : ""}<span class="modifier-hint">${hint}</span>
        </label>${inputs}</div>`;
    }).join("");
  }

  /* A checkbox group with a limit: ticking one past the limit unticks the oldest. */
  function enforceLimit(input) {
    if (input.type !== "checkbox") return;
    const max = parseInt(input.dataset.max, 10);
    const checked = doc.querySelectorAll(`.modifier-check[data-group="${CSS.escape(input.dataset.group)}"]:checked`);
    if (checked.length > max) checked[0].checked = false;
  }

  function openSheet(dish) {
    selected = dish;
    const modalEl = el("itemModal");
    const nameEl = el("modalItemName");
    const container = el("modifierContainer");
    if (!modalEl || !nameEl || !container) return;
    nameEl.textContent = dish.name;
    const note = el("itemNote");
    const takeaway = el("itemTakeaway");
    if (note) note.value = "";
    if (takeaway) takeaway.checked = false;
    showProblem("");
    container.innerHTML = modifierHtml(groupsOf(dish.id));
    modal = win.bootstrap.Modal.getOrCreateInstance(modalEl);
    if (!modalEl.classList.contains("show")) {
      opening = true;
      closeWhenOpen = false;
      modalEl.addEventListener("shown.bs.modal", () => {
        opening = false;
        if (closeWhenOpen) modal.hide();
        closeWhenOpen = false;
      }, { once: true });
    }
    modal.show();
  }

  /* Why the sheet cannot add its dish yet, in words for the cashier, or ""
     when it can: a required group has no pick (the server refuses that
     dish too). */
  function sheetProblem() {
    if (!selected) return "";
    const missing = Array.from(doc.querySelectorAll('#modifierContainer .modifier-group[data-required="1"]'))
      .find((group) => !group.querySelector(".modifier-check:checked"));
    return missing ? `Please choose an option for "${missing.dataset.group}".` : "";
  }

  function showProblem(text) {
    const box = el("sheetProblem");
    if (!box) return;
    box.textContent = text;
    box.hidden = !text;
  }

  /* What the sheet says: the dish with its note, modifiers and price. */
  function readSheet() {
    if (!selected) return null;
    const names = [];
    const ids = [];
    let extra = 0;
    doc.querySelectorAll(".modifier-check:checked").forEach((cb) => {
      names.push(cb.value);
      ids.push(parseInt(cb.id.replace("mod_", ""), 10));
      extra += parseFloat(cb.getAttribute("data-price") || 0);
    });
    // The note is only what was typed: the modifiers travel as their own
    // ids (and names, for the cart), so a KOT prints each one once.
    const note = (el("itemNote")?.value || "").trim();
    return {
      ...selected,
      price: selected.price + extra,
      note,
      modifiers: ids,
      modifier_names: names,
      is_takeaway: !!el("itemTakeaway")?.checked,
    };
  }

  function closeSheet() {
    if (!modal) return;
    // Bootstrap ignores hide() while the sheet is still sliding in, so a
    // quick "Add to Order" would leave it open: close it once it is in.
    if (opening) closeWhenOpen = true;
    else modal.hide();
  }

  /* ---- the counter's cards ------------------------------------------- */

  // A dish can be on the screen twice (under Popular and under its own
  // category): both cards carry the badge.
  const cardsOf = (id) => doc.querySelectorAll('.menu-card[data-id="' + id + '"]');

  function flashCard(id) {
    cardsOf(id).forEach((card) => {
      card.classList.add("just-added");
      setTimeout(() => card.classList.remove("just-added"), 300);
    });
  }

  function syncBadges(cart) {
    doc.querySelectorAll(".menu-card").forEach((c) => c.classList.remove("in-cart"));
    doc.querySelectorAll(".cart-badge").forEach((b) => {
      b.textContent = "0";
    });
    cart.items.forEach((item) => {
      cardsOf(item.id).forEach((card) => {
        card.classList.add("in-cart");
        const badge = card.querySelector(".cart-badge");
        if (badge) badge.textContent = cart.quantityOf(item.id);
      });
    });
  }

  return {
    dishFrom, hasOptions, scrollToCategory, activateFirstCategory, filter,
    openSheet, readSheet, sheetProblem, showProblem, closeSheet, enforceLimit, flashCard, syncBadges,
  };
}
