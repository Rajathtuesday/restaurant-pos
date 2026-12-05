/*
 * The sales report's pure parts (reports/dashboard.html): the export
 * address with the page's filters, and the chart colours for light or
 * dark. Kept apart from the page wiring (dashboard.js) so node can test it.
 */
/* The export address for one report, with the page's filters. */
export function exportUrl(base, search, type) {
  const params = new URLSearchParams(search);
  params.set("type", type);
  return base + "?" + params.toString();
}

export function chartColours(dark) {
  return {
    text: dark ? "#888888" : "#737373",
    grid: dark ? "#262626" : "#eaeaea",
    payments: dark ? ["#ffffff", "#d4af37", "#555555", "#333333"] : ["#111111", "#c5a059", "#aaaaaa", "#e0e0e0"],
    ring: dark ? "#111111" : "#ffffff",
    line: dark ? "#d4af37" : "#111111",
    fill: dark ? ["rgba(212,175,55,0.4)", "rgba(212,175,55,0)"] : ["rgba(17,17,17,0.15)", "rgba(17,17,17,0)"],
    bar: dark ? "rgba(212,175,55,0.75)" : "rgba(197,160,89,0.85)",
    tip: dark ? ["#ffffff", "#111111"] : ["#111111", "#ffffff"],
  };
}

/* Below this width the sales chart is bars; from it up, the smooth line. */
export const PHONE_WIDTH = 768;

/* The hours a phone shows of one day: from the first with takings to the
 * last, so the bars that fit are the hours the restaurant traded. A week
 * or a month (one point a day) keeps every day. */
export function phoneHours(points) {
  if (!points.every((p) => /^\d\d:00$/.test(p.label))) return points;
  const sold = points.flatMap((p, i) => (p.total ? [i] : []));
  if (!sold.length) return points;
  return points.slice(sold[0], sold[sold.length - 1] + 1);
}

/* How the sales chart is drawn at a screen width. A laptop or tablet gets
 * the smooth gold line the owner chose (5 Dec 2026); a phone gets bars of
 * the trading hours only, and as many hour labels as fit. */
export function salesChartPlan(points, width) {
  if (width < PHONE_WIDTH) {
    return { type: "bar", points: phoneHours(points), maxTicks: Math.max(4, Math.floor(width / 48)) };
  }
  return { type: "line", points, maxTicks: undefined };
}
