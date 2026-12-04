/*
 * The few DOM helpers every screen uses.
 */
export const qs = (selector, root = document) => root.querySelector(selector);
export const qsa = (selector, root = document) => Array.from(root.querySelectorAll(selector));

/*
 * One listener on `root` serves every element that carries data-action.
 *
 *   delegate(screen, { "cart.inc": (el) => cart.inc(el.dataset.id) });
 *   <button data-action="cart.inc" data-id="42">+</button>
 *
 * Rows rendered after the listener was added work without re-binding, and
 * a template never needs an onclick attribute.
 */
export function delegate(root, actions, eventName = "click") {
  root.addEventListener(eventName, (event) => {
    const target = event.target.closest("[data-action]");
    if (!target || !root.contains(target)) return;
    const handler = actions[target.dataset.action];
    if (!handler) return;
    handler(target, event);
  });
}

/* Runs `fn` now if the document is parsed, otherwise at DOMContentLoaded. */
export function onReady(fn, doc = document) {
  if (doc.readyState === "loading") {
    doc.addEventListener("DOMContentLoaded", fn, { once: true });
  } else {
    fn();
  }
}

/*
 * How far down the screen `node` reaches while pinned at the top: its
 * sticky top plus its height when it stays put as the page scrolls
 * (position sticky or fixed), 0 when it scrolls away with the page.
 *
 * The header is pinned on a tall screen and scrolls away on a phone held
 * sideways (rasova.css). A bar placed under it, or a jump that leaves room
 * for it, asks this instead of the header's height: three screens put
 * their category bar a header's height down with nothing above it
 * (4 Dec 2026).
 */
export function pinnedBottom(node, win = globalThis) {
  if (!node) return 0;
  const style = win.getComputedStyle(node);
  if (style.position !== "sticky" && style.position !== "fixed") return 0;
  return (parseFloat(style.top) || 0) + node.getBoundingClientRect().height;
}
