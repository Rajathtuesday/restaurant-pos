/*
 * The sales report (reports/dashboard.html): the takings by hour (or day) and
 * the payment-method ring (Chart.js, static/vendor), coloured for light or
 * dark, redrawn by a reload when the theme switches; and the Export menu,
 * whose links carry the report's filters (the period, the outlet) to the
 * export. The filters themselves are shared change actions
 * (core/page_actions.js).
 */
import { theme } from "../core/app.js";
import { delegate } from "../core/dom.js";
import { pageData } from "../core/page_data.js";
import { rupees } from "../core/money.js";
import { PHONE_WIDTH, chartColours, exportUrl, salesChartPlan } from "./dashboard_parts.js";

/* The smooth gold line, its gradient fading down to the axis. Monotone
 * smoothing never swings past its points, so the curve does not dip below
 * zero beside a busy hour (an outside review, 4 Dec 2026). */
function lineDataset(canvas, c, data) {
  const grad = canvas.getContext("2d").createLinearGradient(0, 0, 0, 350);
  grad.addColorStop(0, c.fill[0]);
  grad.addColorStop(1, c.fill[1]);
  return {
    label: "Revenue", data, borderColor: c.line, borderWidth: 2, backgroundColor: grad, fill: true,
    tension: 0.4, cubicInterpolationMode: "monotone",
    pointBackgroundColor: c.ring, pointBorderColor: c.line, pointBorderWidth: 2, pointRadius: 4, pointHoverRadius: 6,
  };
}

/* The takings by hour (or by day): the line on a laptop or tablet, bars of
 * the trading hours on a phone (salesChartPlan). */
function drawSales(Chart, c, hourly) {
  const canvas = document.getElementById("salesChart");
  if (!canvas || !Array.isArray(hourly)) return null;
  const plan = salesChartPlan(hourly, window.innerWidth);
  const data = plan.points.map((h) => h.total || 0);
  const dataset = plan.type === "line"
    ? lineDataset(canvas, c, data)
    : { label: "Revenue", data, backgroundColor: c.bar, hoverBackgroundColor: c.line, borderWidth: 0, maxBarThickness: 28 };
  return new Chart(canvas, {
    type: plan.type,
    data: { labels: plan.points.map((h) => h.label), datasets: [dataset] },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        legend: { display: false },
        tooltip: {
          backgroundColor: c.tip[0], titleColor: c.tip[1], bodyColor: c.tip[1],
          titleFont: { family: "'DM Serif Display', serif", size: 14 }, bodyFont: { family: "'Outfit', sans-serif", size: 13 },
          padding: 12, displayColors: false, cornerRadius: 0,
          callbacks: { label: (ctx) => rupees(ctx.parsed.y) },
        },
      },
      scales: {
        y: { beginAtZero: true, grid: { color: c.grid, drawBorder: false }, border: { display: false }, ticks: { padding: 10 } },
        x: { grid: { display: false }, border: { display: false }, ticks: { padding: 10, maxRotation: 0, maxTicksLimit: plan.maxTicks } },
      },
    },
  });
}

function drawCharts(Chart, dark) {
  const c = chartColours(dark);
  Chart.defaults.color = c.text;
  Chart.defaults.font.family = "'Outfit', sans-serif";
  Chart.defaults.font.size = 11;
  const payments = pageData("payments-data");
  const hourly = pageData("hourly-data");

  const ring = document.getElementById("paymentChart");
  if (ring && Array.isArray(payments)) {
    new Chart(ring, {
      type: "doughnut",
      data: {
        labels: payments.map((p) => p.method),
        datasets: [{ data: payments.map((p) => p.total || 0), backgroundColor: c.payments, borderWidth: 1, borderColor: c.ring, hoverOffset: 4 }],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { position: "bottom", labels: { padding: 20, usePointStyle: true, boxWidth: 8, font: { family: "'Outfit', sans-serif", size: 10, weight: "500" } } } },
        cutout: "80%",
      },
    });
  }

  // A phone turned sideways (or a window narrowed) crosses PHONE_WIDTH:
  // the chart is drawn again the other way.
  let sales = drawSales(Chart, c, hourly);
  window.matchMedia(`(max-width: ${PHONE_WIDTH - 0.02}px)`).addEventListener("change", () => {
    if (sales) sales.destroy();
    sales = drawSales(Chart, c, hourly);
  });
}

if (typeof document !== "undefined") {
  delegate(document.body, {
    "report.export": (link, event) => {
      event.preventDefault();
      window.location.href = exportUrl(link.dataset.url, window.location.search, link.dataset.type);
    },
  });
  if (window.Chart) drawCharts(window.Chart, theme.isDark());
  window.addEventListener("themeChanged", () => window.location.reload());
}
