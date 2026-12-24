import {
  CandlestickSeries, HistogramSeries, LineSeries, LineStyle, createChart, createSeriesMarkers,
  type IChartApi, type IPriceLine, type ISeriesApi, type MouseEventParams, type SeriesMarker, type Time, type UTCTimestamp,
} from "lightweight-charts";
import { useEffect, useMemo, useRef, useState } from "react";
import { chartDate, compact, decimals, price, signedPercent, tone } from "../format";
import type { Bar } from "../live";
import type { Mode } from "../store";
import type { ChartData, Drawings, StudyData } from "../types";
import { chartOptions, palette } from "./theme";

export interface ChartLine { id: string; price: number; label: string; color: "entry" | "stop" | "target" | "ai" | "level" | "alert"; onDrag?: (price: number) => void }
export interface Marker { time: number; buy: boolean; text: string }
interface Props {
  data: ChartData; live: Bar | null; interval: string; theme: string; safeColors: boolean; lines: ChartLine[]; markers: Marker[]; drawings: Drawings; mode: Mode;
  onDraw: (d: Drawings) => void; onRemoveStudy: (i: number) => void; labels: Record<string, string>; focusTime?: number | null;
}
const T = (n: number) => n as UTCTimestamp;

export function studyLabel(s: { name: string; params: Record<string, unknown> }, labels: Record<string, string>) {
  const nums = Object.values(s.params).filter((v) => typeof v === "number");
  return `${labels[s.name] ?? s.name}${nums.length ? ` ${nums.join(", ")}` : ""}`;
}

export default function PriceChart(p: Props) {
  const box = useRef<HTMLDivElement>(null);
  const live = useRef(p);
  live.current = p;
  const chart = useRef<{ api: IChartApi; candles: ISeriesApi<"Candlestick">; volume: ISeriesApi<"Histogram">; studies: ISeriesApi<any>[][]; markers: ReturnType<typeof createSeriesMarkers<Time>>; trends: ISeriesApi<"Line">[]; lines: Map<string, IPriceLine> } | null>(null);
  const range = useRef<{ key: string; value: { from: number; to: number } | null }>({ key: "", value: null });
  const [hover, setHover] = useState<number | null>(null);
  const [paneTops, setPaneTops] = useState<number[]>([]);
  const start = useRef<{ time: number; price: number } | null>(null);
  const colors = useMemo(() => palette(p.safeColors), [p.theme, p.safeColors]);
  const market = `${p.data.instrument.symbol}|${p.interval}`;
  const shape = JSON.stringify([market, p.theme, p.safeColors, p.data.studies.map((s) => [s.name, s.params])]);

  useEffect(() => {
    const api = createChart(box.current!, chartOptions(colors));
    api.timeScale().applyOptions({ timeVisible: !["1d", "1wk"].includes(p.interval), rightOffset: 6, minBarSpacing: 1 });
    const digits = decimals(live.current.data.close.at(-1) ?? 100);
    const candles = api.addSeries(CandlestickSeries, {
      upColor: colors.up, downColor: colors.down, wickUpColor: colors.up, wickDownColor: colors.down, borderVisible: false,
      priceFormat: { type: "price", precision: digits, minMove: 10 ** -digits },
    });
    const volume = api.addSeries(HistogramSeries, { priceScaleId: "volume", priceFormat: { type: "volume" }, lastValueVisible: false, priceLineVisible: false });
    api.priceScale("volume").applyOptions({ scaleMargins: { top: 0.84, bottom: 0 } });
    api.priceScale("right").applyOptions({ scaleMargins: { top: 0.1, bottom: 0.18 } });
    let pane = 0, slot = 0;
    const studies = live.current.data.studies.map((s) => {
      const target = s.overlay ? 0 : ++pane;
      const main = colors.series[slot++ % colors.series.length];
      return Object.keys(s.lines).map((k, i) => k === "histogram"
        ? api.addSeries(HistogramSeries, { priceLineVisible: false, lastValueVisible: false, color: colors.text }, target)
        : api.addSeries(LineSeries, { color: s.name === "bbands" || i === 0 ? main : colors.series[(slot++) % colors.series.length], lineWidth: s.name === "bbands" && i > 0 ? 1 : 2, priceLineVisible: false, lastValueVisible: !s.overlay && i === 0, crosshairMarkerVisible: false,
          ...(s.name === "rsi" || s.name === "stoch" ? { autoscaleInfoProvider: () => ({ priceRange: { minValue: 0, maxValue: 100 } }) } : {}) }, target));
    });
    live.current.data.studies.forEach((s, i) => {
      const guides = s.name === "rsi" ? [30, 70] : s.name === "stoch" ? [20, 80] : [];
      for (const g of guides) studies[i][0].createPriceLine({ price: g, color: colors.text, lineWidth: 1, lineStyle: LineStyle.Dashed, axisLabelVisible: false, title: "" });
    });
    api.panes().forEach((x, i) => x.setStretchFactor(i ? 1 : Math.max(3, pane * 1.6)));
    chart.current = { api, candles, volume, studies, markers: createSeriesMarkers(candles, []), trends: [], lines: new Map() };

    const move = (e: MouseEventParams) => setHover(e.time === undefined || e.logical === undefined ? null : Math.round(e.logical));
    const click = (e: MouseEventParams) => {
      const { mode, drawings, onDraw } = live.current;
      if (mode === "none" || !e.point || e.paneIndex) return;
      const at = candles.coordinateToPrice(e.point.y);
      if (at === null) return;
      const rounded = Number(at.toFixed(digits));
      if (mode === "level") return onDraw({ ...drawings, levels: [...drawings.levels, { price: rounded, label: "" }] });
      if (e.time === undefined) return;
      const time = e.time as number;
      if (!start.current) { start.current = { time, price: rounded }; return; }
      const a = start.current; start.current = null;
      if (a.time === time) return;
      const [x, y] = a.time < time ? [a, { time, price: rounded }] : [{ time, price: rounded }, a];
      onDraw({ ...drawings, trends: [...drawings.trends, { t1: x.time, p1: x.price, t2: y.time, p2: y.price }] });
    };
    api.subscribeCrosshairMove(move); api.subscribeClick(click);
    const layout = () => { let y = 0; setPaneTops(api.panes().map((x) => { const top = y; y += x.getHeight() + 1; return top; })); };
    const watch = new ResizeObserver(() => requestAnimationFrame(() => chart.current?.api === api && layout()));
    watch.observe(box.current!); requestAnimationFrame(() => chart.current?.api === api && layout());
    return () => { range.current.value = api.timeScale().getVisibleLogicalRange(); watch.disconnect(); chart.current = null; api.remove(); };
  }, [shape]);

  useEffect(() => {
    const c = chart.current; if (!c) return;
    const { data } = p;
    c.candles.setData(data.times.map((t, i) => ({ time: T(t), open: data.open[i], high: data.high[i], low: data.low[i], close: data.close[i] })));
    c.volume.setData(data.times.map((t, i) => ({ time: T(t), value: data.volume[i], color: (data.close[i] >= data.open[i] ? colors.up : colors.down) + "55" })));
    data.studies.forEach((s, i) => Object.entries(s.lines).forEach(([k, v], j) => c.studies[i]?.[j]?.setData(v.map((x, n) =>
      x === null ? { time: T(data.times[n]) } : { time: T(data.times[n]), value: x, ...(k === "histogram" ? { color: x >= 0 ? colors.up : colors.down } : {}) }))));
    if (range.current.key !== market) {
      range.current = { key: market, value: null };
      c.api.timeScale().setVisibleLogicalRange({ from: data.times.length - 160, to: data.times.length + 6 });
    } else if (range.current.value) {
      c.api.timeScale().setVisibleLogicalRange(range.current.value as any); range.current.value = null;
    }
  }, [p.data, shape]);

  useEffect(() => { // the newest price, without drawing everything again
    const c = chart.current;
    if (c && p.live && p.live.time >= p.data.times[p.data.times.length - 1]) c.candles.update({ ...p.live, time: T(p.live.time) });
  }, [p.live, p.data, shape]);

  const nearest = (t: number) => { const a = p.data.times; let lo = 0, hi = a.length - 1; if (!a.length || t < a[0]) return -1; while (lo < hi) { const m = (lo + hi + 1) >> 1; if (a[m] <= t) lo = m; else hi = m - 1; } return lo; };

  useEffect(() => {
    const c = chart.current; if (!c) return;
    const out: SeriesMarker<Time>[] = [];
    for (const m of p.markers) { const i = nearest(m.time); if (i >= 0) out.push({ time: T(p.data.times[i]), position: m.buy ? "belowBar" : "aboveBar", shape: m.buy ? "arrowUp" : "arrowDown", color: m.buy ? colors.up : colors.down, text: m.text }); }
    c.markers.setMarkers(out.sort((a, b) => (a.time as number) - (b.time as number)));
  }, [p.markers, p.data, shape]);

  useEffect(() => {
    const c = chart.current; if (!c) return;
    for (const l of c.lines.values()) c.candles.removePriceLine(l);
    c.lines.clear();
    const tint = { entry: colors.ink, stop: colors.down, target: colors.up, ai: colors.accent, level: colors.text, alert: colors.series[3] };
    for (const l of p.lines) c.lines.set(l.id, c.candles.createPriceLine({ price: l.price, title: l.label, color: tint[l.color], lineWidth: 1, lineStyle: l.color === "entry" ? LineStyle.Solid : LineStyle.Dashed, axisLabelVisible: true }));
    for (const t of c.trends) c.api.removeSeries(t);
    c.trends = p.drawings.trends.flatMap((t) => {
      const a = nearest(t.t1), b = nearest(t.t2);
      if (a < 0 || a === b) return [];
      const s = c.api.addSeries(LineSeries, { color: colors.accent, lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false, autoscaleInfoProvider: () => null });
      s.setData([{ time: T(p.data.times[a]), value: t.p1 }, { time: T(p.data.times[b]), value: t.p2 }]);
      return [s];
    });
  }, [JSON.stringify(p.lines), p.drawings, shape, p.data.times.length]);

  useEffect(() => { if (p.mode !== "trend") start.current = null; }, [p.mode]);
  useEffect(() => {
    if (!p.focusTime || !chart.current) return;
    const i = nearest(p.focusTime);
    if (i >= 0) chart.current.api.timeScale().setVisibleLogicalRange({ from: i - 60, to: i + 60 });
  }, [p.focusTime, shape]);

  // Drag a stop loss, take profit or drawn level up and down.
  const grab = (y: number) => { const c = chart.current; return c && live.current.mode === "none" ? live.current.lines.find((l) => l.onDrag && Math.abs((c.candles.priceToCoordinate(l.price) ?? -99) - y) < 6) : undefined; };
  const top = (e: { clientY: number }) => e.clientY - box.current!.getBoundingClientRect().top;
  const down = (e: React.PointerEvent) => {
    const line = grab(top(e)), c = chart.current;
    if (!line || !c || e.button) return;
    e.preventDefault(); e.stopPropagation();
    c.api.applyOptions({ handleScroll: false, handleScale: false });
    let at = line.price;
    const move = (ev: PointerEvent) => { const v = c.candles.coordinateToPrice(top(ev)); if (v !== null && v > 0) { at = Number(v.toFixed(decimals(v))); c.lines.get(line.id)?.applyOptions({ price: at }); } };
    const up = () => { removeEventListener("pointermove", move); c.api.applyOptions({ handleScroll: true, handleScale: true }); if (at !== line.price) line.onDrag!(at); };
    addEventListener("pointermove", move); addEventListener("pointerup", up, { once: true });
  };

  const n = p.data.times.length, i = hover !== null && hover >= 0 && hover < n ? hover : n - 1;
  const d = p.data, added = !!p.live && p.live.time > d.times[n - 1], now = p.live && (added ? hover === null || hover >= n : i === n - 1) ? p.live : null;
  const shown = now ?? { time: d.times[i], open: d.open[i], high: d.high[i], low: d.low[i], close: d.close[i] }, before = now && added ? d.close[n - 1] : d.close[i - 1];
  const change = before ? 100 * (shown.close / before - 1) : null;
  let pane = 0;
  const legend = (s: StudyData, index: number) => (
    <div className="study" key={index}><span>{studyLabel(s, p.labels)}</span>
      {Object.entries(s.lines).map(([k, v], j) => <b key={k}>{k !== "value" && Object.keys(s.lines).length > 1 && <em>{k}</em>}{v[i] === null ? "–" : <><i style={{ background: seriesColor(p.data.studies, index, j, colors.series, k === "histogram" ? colors.text : undefined) }} />{price(v[i])}</>}</b>)}
      <button type="button" aria-label={`Remove ${studyLabel(s, p.labels)}`} onClick={() => p.onRemoveStudy(index)}>×</button></div>
  );
  return (
    <div className={`price-chart ${p.mode !== "none" ? "drawing" : ""}`} onPointerDownCapture={down}
      onPointerMove={(e) => { box.current!.style.cursor = grab(top(e)) ? "ns-resize" : ""; }}>
      <div className="chart-box" ref={box} role="img" aria-label={`${d.instrument.name} price chart. Last price ${price(d.close[n - 1])} ${d.instrument.currency}.`} />
      <div className="legend">
        <div className="ohlc"><time>{chartDate(shown.time, !["1d", "1wk"].includes(p.interval))}</time>
          {(["open", "high", "low", "close"] as const).map((k) => <span key={k}>{k[0].toUpperCase()}<b>{price(shown[k])}</b></span>)}
          {!(now && added) && <span>Vol<b>{compact(d.volume[i])}</b></span>}<span className={tone(change)}>{signedPercent(change)}</span></div>
        {d.studies.map((s, x) => s.overlay && legend(s, x))}
      </div>
      {d.studies.map((s, x) => { if (s.overlay) return null; pane += 1; return paneTops[pane] === undefined ? null : <div className="legend" key={x} style={{ top: paneTops[pane] + 4 }}>{legend(s, x)}</div>; })}
    </div>
  );
}

/** Mirrors the order colours are handed out when the chart is built. */
function seriesColor(studies: StudyData[], index: number, line: number, series: string[], fixed?: string) {
  if (fixed) return fixed;
  let slot = 0;
  for (let s = 0; s < studies.length; s++) {
    const main = slot++;
    const keys = Object.keys(studies[s].lines);
    for (let i = 0; i < keys.length; i++) {
      const c = keys[i] === "histogram" ? -1 : studies[s].name === "bbands" || i === 0 ? main : slot++;
      if (s === index && i === line) return series[c % series.length];
    }
  }
  return series[0];
}
