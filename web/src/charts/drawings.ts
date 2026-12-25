import type { IChartApi, ISeriesApi, ISeriesPrimitive, Logical, SeriesAttachedParameter, Time } from "lightweight-charts";
import { chartDate, price, signedPercent } from "../format";
import type { Shape, ShapeKind, ShapePoint } from "../types";

/** How many points each drawing needs. */
export const POINTS: Record<ShapeKind, number> = { level: 1, trend: 2, ray: 2, channel: 3, box: 2, fib: 2, vertical: 1, text: 1, measure: 2 };
const FIB = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1];
const REACH = 6;

interface Colors { up: string; down: string; ink: string; text: string; panel: string; accent: string; series: string[] }
/** The colours a drawing can have. A drawing keeps the number, so it follows the theme. */
export const tints = (c: Colors) => [c.accent, c.series[0], c.series[1], c.series[3], c.series[4], c.ink];
export interface Shown { shapes: Shape[]; pending: Shape | null; selected: string | null; times: number[]; step: number; intraday: boolean; /** Where the indicator names are: left, top, right, bottom. */ covered: Area[] }
type Area = [number, number, number, number];
interface XY { x: number; y: number }

const away = (p: XY, a: XY, b: XY) => {
  const dx = b.x - a.x, dy = b.y - a.y, t = Math.max(0, Math.min(1, ((p.x - a.x) * dx + (p.y - a.y) * dy) / (dx * dx + dy * dy || 1)));
  return Math.hypot(p.x - a.x - t * dx, p.y - a.y - t * dy);
};

/** The user's drawings, painted with the chart so they stay in place while it moves. */
export class DrawingLayer implements ISeriesPrimitive<Time> {
  private chart!: IChartApi;
  private series!: ISeriesApi<"Candlestick">;
  private ask = () => {};
  private words = new Map<string, number>(); // how wide each text came out

  constructor(private state: () => Shown, private colors: Colors) {}

  attached(p: SeriesAttachedParameter<Time>) { this.chart = p.chart as IChartApi; this.series = p.series as ISeriesApi<"Candlestick">; this.ask = p.requestUpdate; }
  detached() { this.ask = () => {}; }
  update() { this.ask(); }

  x(t: number): number {
    const { times: a, step } = this.state(), last = a.length - 1;
    let at: number;
    if (t >= a[last]) at = last + (t - a[last]) / step;
    else if (t < a[0]) at = (t - a[0]) / step;
    else { let lo = 0, hi = last; while (lo < hi) { const m = (lo + hi + 1) >> 1; if (a[m] <= t) lo = m; else hi = m - 1; } at = lo + (t - a[lo]) / (a[lo + 1] - a[lo]); }
    const low = Math.floor(at), one = this.chart.timeScale().logicalToCoordinate(low as Logical) ?? -1e4;
    return at === low ? one : one + (at - low) * ((this.chart.timeScale().logicalToCoordinate((low + 1) as Logical) ?? one) - one);
  }
  y(p: number): number { return this.series.priceToCoordinate(p) ?? -1e4; }

  /** The bar and price under the pointer. Bars after the newest one count too. */
  point(x: number, y: number, snap?: { open: number[]; high: number[]; low: number[]; close: number[] }): ShapePoint | null {
    const { times: a, step } = this.state(), p = this.series.coordinateToPrice(y), at = this.chart.timeScale().coordinateToLogical(x);
    if (p === null || at === null) return null;
    const i = Math.max(0, Math.round(at)), t = i < a.length ? a[i] : a[a.length - 1] + (i - a.length + 1) * step;
    const near = snap && i < a.length ? [snap.high[i], snap.low[i], snap.open[i], snap.close[i]].map((v) => [Math.abs(this.y(v) - y), v]).sort((m, n) => m[0] - n[0])[0] : null;
    return { t, p: near && near[0] <= REACH ? near[1] : p };
  }

  private at(s: Shape): XY[] { return s.points.map((q) => ({ x: this.x(q.t), y: this.y(q.p) })); }
  private rayEnd([a, b]: XY[], w: number): XY {
    if (Math.abs(b.x - a.x) < 0.5) return { x: a.x, y: b.y >= a.y ? 1e4 : -1e4 };
    const x = b.x > a.x ? Math.max(w, b.x) : Math.min(0, b.x);
    return { x, y: a.y + ((x - a.x) * (b.y - a.y)) / (b.x - a.x) };
  }
  /** How far the second line of a channel lies from the first. */
  private gap([a, b, c]: XY[]): number { return c.y - (a.y + ((c.x - a.x) * (b.y - a.y)) / (b.x - a.x || 1)); }

  /** The drawing under the pointer, and which of its points, or -1 for the drawing as a whole. The newest wins. */
  hit(x: number, y: number): { id: string; handle: number } | null {
    const { shapes, selected } = this.state(), p = { x, y }, w = this.chart.timeScale().width();
    for (const s of [...shapes].reverse().sort((a, b) => +(b.id === selected) - +(a.id === selected))) {
      const q = this.at(s), [a, b] = q;
      if (s.id === selected && s.kind !== "level" && s.kind !== "vertical") { const handle = q.findIndex((h) => Math.hypot(h.x - x, h.y - y) <= REACH + 3); if (handle >= 0) return { id: s.id, handle }; }
      const box = b && [Math.min(a.x, b.x), Math.max(a.x, b.x), Math.min(a.y, b.y), Math.max(a.y, b.y)];
      const on = s.kind === "level" ? Math.abs(a.y - y) : s.kind === "vertical" ? Math.abs(a.x - x)
        : s.kind === "text" ? (x >= a.x - 4 && x <= a.x + (this.words.get(s.id) ?? 40) + 4 && Math.abs(y - a.y) <= 10 ? 0 : 99)
        : s.kind === "trend" ? away(p, a, b) : s.kind === "ray" ? away(p, a, this.rayEnd(q, w))
        : s.kind === "channel" ? Math.min(away(p, a, b), away(p, { x: a.x, y: a.y + this.gap(q) }, { x: b.x, y: b.y + this.gap(q) }))
        : s.kind === "fib" ? (x >= box[0] - REACH && x <= box[1] + REACH ? Math.min(...FIB.map((f) => Math.abs(b.y + (a.y - b.y) * f - y))) : 99)
        : Math.min(...[[0, 2, 1, 2], [0, 3, 1, 3], [0, 2, 0, 3], [1, 2, 1, 3]].map(([m, n, u, v]) => away(p, { x: box[m], y: box[n] }, { x: box[u], y: box[v] })));
      if (on <= REACH) return { id: s.id, handle: -1 };
    }
    return null;
  }

  private views = [{ zOrder: () => "top" as const, renderer: () => ({ draw: (target: any) => target.useMediaCoordinateSpace((s: { context: CanvasRenderingContext2D; mediaSize: { width: number; height: number } }) => this.paint(s.context, s.mediaSize.width, s.mediaSize.height)) }) }];
  paneViews() { return this.views; }
  priceAxisViews() {
    const c = tints(this.colors);
    return this.state().shapes.filter((s) => s.kind === "level").map((s) => ({ coordinate: () => this.y(s.points[0].p), text: () => price(s.points[0].p), textColor: () => this.colors.panel, backColor: () => c[s.color ?? 5] ?? c[5] }));
  }

  private paint(g: CanvasRenderingContext2D, w: number, h: number) {
    const { shapes, pending, selected, times, step, intraday, covered } = this.state();
    if (!times.length) return;
    g.save(); g.font = '12px "Inter Variable", system-ui, sans-serif'; g.textBaseline = "middle"; g.lineJoin = "round";
    const line = (a: XY, b: XY) => { g.beginPath(); g.moveTo(a.x, a.y); g.lineTo(b.x, b.y); g.stroke(); };
    const tag = (text: string, x: number, y: number, fill: string, ink = this.colors.panel) => { const wide = g.measureText(text).width; g.fillStyle = fill; g.beginPath(); g.roundRect(x, y - 10, wide + 12, 20, 4); g.fill(); g.fillStyle = ink; g.fillText(text, x + 6, y + 0.5); };
    const taken = [...covered], names: (() => void)[] = [];
    /** Writes a drawing's name beside it, clear of the other names. */
    const name = (text: string, x: number, y: number, tint: string) => names.push(() => {
      g.font = '600 12px "Inter Variable", system-ui, sans-serif';
      const wide = g.measureText(text).width + 15, left = Math.max(6, Math.min(x, w - wide - 6));
      const free = Array.from({ length: 16 }, (_, k) => k).flatMap((k) => [[left + (k * (wide + 8)) / 2, y - 12], [left + (k * (wide + 8)) / 2, y + 12]])
        .find(([m, n]) => m + wide < w && n > 10 && n < h - 10 && taken.every(([a, b, c, d]) => m + wide < a || m > c || n + 9 < b || n - 9 > d));
      if (!free) return;
      const [m, n] = free;
      taken.push([m, n - 9, m + wide, n + 9]);
      g.globalAlpha = 0.82; g.fillStyle = this.colors.panel; g.beginPath(); g.roundRect(m, n - 9, wide, 18, 4); g.fill(); g.globalAlpha = 1; g.fillStyle = tint; g.fillRect(m + 3, n - 6, 3, 12); g.fillStyle = this.colors.ink; g.fillText(text, m + 10, n + 0.5);
    });
    for (const s of pending ? [...shapes, pending] : shapes) {
      const q = this.at(s), [a, b] = q, on = s.id === selected, tint = tints(this.colors)[s.color ?? (s.kind === "level" ? 5 : 0)] ?? this.colors.accent;
      g.strokeStyle = g.fillStyle = tint; g.lineWidth = on ? 2.5 : 1.75; g.setLineDash([]);
      if (s.kind === "level") { g.lineWidth = on ? 2 : 1; g.setLineDash([6, 4]); line({ x: 0, y: a.y }, { x: w, y: a.y }); }
      else if (s.kind === "vertical") { g.lineWidth = on ? 2 : 1; g.setLineDash([6, 4]); line({ x: a.x, y: 0 }, { x: a.x, y: h }); tag(chartDate(s.points[0].t, intraday), a.x + 5, h - 16, tint); }
      else if (s.kind === "trend") line(a, b);
      else if (s.kind === "ray") line(a, this.rayEnd(q, w));
      else if (s.kind === "channel") {
        line(a, b);
        if (q.length > 2) { const d = this.gap(q); g.globalAlpha = 0.12; g.beginPath(); g.moveTo(a.x, a.y); g.lineTo(b.x, b.y); g.lineTo(b.x, b.y + d); g.lineTo(a.x, a.y + d); g.fill(); g.globalAlpha = 1; line({ x: a.x, y: a.y + d }, { x: b.x, y: b.y + d }); }
      } else if (s.kind === "box") { g.globalAlpha = 0.14; g.fillRect(a.x, a.y, b.x - a.x, b.y - a.y); g.globalAlpha = 1; g.strokeRect(a.x, a.y, b.x - a.x, b.y - a.y); }
      else if (s.kind === "fib") {
        const left = Math.min(a.x, b.x), right = Math.max(a.x, b.x), [pa, pb] = s.points;
        g.globalAlpha = 0.5; g.lineWidth = 1; g.setLineDash([3, 3]); line(a, b); g.setLineDash([]); g.globalAlpha = 1;
        FIB.forEach((f, i) => {
          const y = b.y + (a.y - b.y) * f;
          if (i) { const above = b.y + (a.y - b.y) * FIB[i - 1]; g.globalAlpha = i % 2 ? 0.1 : 0.04; g.fillStyle = tint; g.fillRect(left, above, right - left, y - above); g.globalAlpha = 1; }
          g.lineWidth = on ? 2 : 1; line({ x: left, y }, { x: right, y });
          if (Math.abs(b.y - a.y) < 90 && f % 1) return; // too flat for every label
          const text = `${(f * 100).toFixed(f % 1 && f !== 0.5 ? 1 : 0)}%  ${price(pb.p + (pa.p - pb.p) * f)}`, wide = g.measureText(text).width;
          g.fillStyle = this.colors.ink; g.fillText(text, right + 6 + wide < w ? right + 6 : left - wide - 6 > 0 ? left - wide - 6 : Math.max(4, Math.min(right, w) - wide - 4), y);
        });
      } else if (s.kind === "text") { g.font = '600 13px "Inter Variable", system-ui, sans-serif'; g.fillText(s.text ?? "", a.x, a.y); this.words.set(s.id, g.measureText(s.text ?? "").width); g.font = '12px "Inter Variable", system-ui, sans-serif'; }
      else if (s.kind === "measure") {
        const [pa, pb] = s.points, up = pb.p >= pa.p, c = up ? this.colors.up : this.colors.down;
        g.fillStyle = c; g.globalAlpha = 0.18; g.fillRect(a.x, a.y, b.x - a.x, b.y - a.y); g.globalAlpha = 1; g.strokeStyle = c; g.lineWidth = 1.5; line({ x: b.x, y: a.y }, b); line({ x: a.x, y: b.y }, b);
        const place = (t: number) => { if (t >= times[times.length - 1]) return times.length - 1 + Math.round((t - times[times.length - 1]) / step); let n = 0; while (n < times.length && times[n] < t) n++; return n; };
        const bars = Math.abs(place(pb.t) - place(pa.t)), text = `${up ? "+" : ""}${price(pb.p - pa.p)} (${signedPercent((pb.p / pa.p - 1) * 100)}), ${bars} ${bars === 1 ? "bar" : "bars"}`, wide = g.measureText(text).width + 12;
        tag(text, Math.max(4, Math.min((a.x + b.x - wide) / 2, w - wide - 4)), Math.max(12, Math.min(b.y + (up ? -16 : 16), h - 12)), this.colors.ink);
      }
      if (s.text && s.kind !== "text") {
        if (s.kind === "level") name(s.text, 6, a.y, tint);
        else if (s.kind === "vertical") name(s.text, a.x + 5, 40, tint);
        else if (s.kind === "fib" || s.kind === "box") name(s.text, Math.min(a.x, b.x), Math.min(a.y, b.y), tint);
        else { const end = s.kind === "ray" ? this.rayEnd(q, w) : b, x = Math.max(a.x, 6); name(s.text, x, a.y + ((x - a.x) * (end.y - a.y)) / (end.x - a.x || 1), tint); }
      }
      if ((on || s === pending) && !["level", "vertical", "measure"].includes(s.kind)) for (const k of q) { g.setLineDash([]); g.beginPath(); g.arc(k.x, k.y, 5, 0, 7); g.fillStyle = this.colors.panel; g.fill(); g.strokeStyle = tint; g.lineWidth = 2; g.stroke(); }
    }
    g.setLineDash([]); names.forEach((f) => f());
    g.restore();
  }
}
