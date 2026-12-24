import { ColorType, LineStyle, type ChartOptions, type DeepPartial } from "lightweight-charts";

const read = (n: string) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
export const palette = (safe: boolean) => ({
  up: read(safe ? "--safe-up" : "--up"), down: read(safe ? "--safe-down" : "--down"), text: read("--muted"), ink: read("--ink"),
  grid: read("--grid"), line: read("--line"), panel: read("--panel"), accent: read("--accent"),
  series: [1, 2, 3, 4, 5].map((i) => read(`--series-${i}`)),
});
export const chartOptions = (p: ReturnType<typeof palette>): DeepPartial<ChartOptions> => ({
  autoSize: true,
  layout: { background: { type: ColorType.Solid, color: "transparent" }, textColor: p.text, fontFamily: '"Inter Variable", system-ui, sans-serif', fontSize: 12, panes: { separatorColor: p.line, separatorHoverColor: p.grid } },
  grid: { vertLines: { color: p.grid }, horzLines: { color: p.grid } },
  rightPriceScale: { borderColor: p.line }, timeScale: { borderColor: p.line },
  crosshair: { vertLine: { color: p.text, style: LineStyle.Dashed, width: 1, labelBackgroundColor: "#434955" }, horzLine: { color: p.text, style: LineStyle.Dashed, width: 1, labelBackgroundColor: "#434955" } },
});
