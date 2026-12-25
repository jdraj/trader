import {
  CandlestickSeries, HistogramSeries, LineSeries, LineStyle, createChart, createSeriesMarkers,
  type IChartApi, type IPriceLine, type ISeriesApi, type MouseEventParams, type SeriesMarker, type Time, type UTCTimestamp,
} from "lightweight-charts";
import { useEffect, useMemo, useRef, useState } from "react";
import { chartDate, compact, decimals, price, signedPercent, tone } from "../format";
import type { Bar } from "../live";
import type { Mode } from "../store";
import type { ChartData, Shape, ShapeKind, StudyData } from "../types";
import { Button } from "../ui";
import { DrawingLayer, POINTS, tints } from "./drawings";
import { chartOptions, palette } from "./theme";

export interface ChartLine { id: string; price: number; label: string; color: "entry" | "stop" | "target" | "ai" | "alert"; onDrag?: (price: number) => void }
export interface Marker { time: number; buy: boolean; text: string }
interface Props {
  data: ChartData; live: Bar | null; interval: string; theme: string; safeColors: boolean; lines: ChartLine[]; markers: Marker[]; drawings: Shape[]; mode: Mode;
  onDraw: (d: Shape[]) => void; onDrawn: () => void; onRemoveStudy: (i: number) => void; /** How many bars fit between the left edge and the newest one. */ onBars?: (n: number) => void; labels: Record<string, string>; focusTime?: number | null;
}
const T = (n: number) => n as UTCTimestamp;
const STEP: Record<string, number> = { "1m": 60, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "1d": 86400, "1wk": 604800 };
/** A drawing the user changed is theirs, so the assistant leaves it alone from then on. */
const mine = ({ by: _, ...s }: Shape): Shape => s;
const TINTS = ["Lime", "Blue", "Orange", "Yellow", "Pink", "Plain"];

export function studyLabel(s: { name: string; params: Record<string, unknown> }, labels: Record<string, string>) {
  const nums = Object.values(s.params).filter((v) => typeof v === "number");
  return `${labels[s.name] ?? s.name}${nums.length ? ` ${nums.join(", ")}` : ""}`;
}

/** Lets what's in the price pane fade in from left to right, by moving a picture of the pane without it out of the way. Grid and scales stay still. */
function sweep(box: HTMLElement, api: IChartApi) {
  const [cover, edge, still] = ["chart-reveal", "", ""].map((name) => Object.assign(document.createElement("div"), { className: name }));
  const picture = api.takeScreenshot();
  Object.assign(picture.style, { width: `${box.clientWidth}px`, height: `${box.clientHeight}px` });
  Object.assign(cover.style, { width: `${api.timeScale().width()}px`, height: `${api.panes()[0].getHeight()}px` });
  still.append(picture); edge.append(still); cover.append(edge); box.append(cover);
  const end = () => { cover.remove(); box.removeEventListener("pointerdown", end); box.removeEventListener("wheel", end); };
  edge.addEventListener("animationend", end); box.addEventListener("pointerdown", end); box.addEventListener("wheel", end, { passive: true }); // the picture would be wrong once the chart moves
  return end;
}

export default function PriceChart(p: Props) {
  const box = useRef<HTMLDivElement>(null);
  const live = useRef(p);
  live.current = p;
  const chart = useRef<{ api: IChartApi; candles: ISeriesApi<"Candlestick">; volume: ISeriesApi<"Histogram">; studies: ISeriesApi<any>[][]; markers: ReturnType<typeof createSeriesMarkers<Time>>; layer: DrawingLayer; lines: Map<string, IPriceLine> } | null>(null);
  const range = useRef<{ key: string; value: { from: number; to: number } | null }>({ key: "", value: null });
  const [hover, setHover] = useState<number | null>(null);
  const [paneTops, setPaneTops] = useState<number[]>([]);
  const [selected, setSelected] = useState<string | null>(null), [typing, setTyping] = useState<{ shape: Shape; x: number; y: number } | null>(null);
  const pending = useRef<Shape | null>(null), moving = useRef<Shape | null>(null), picked = useRef(selected); // being drawn, and being dragged
  picked.current = selected;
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
    const layer = new DrawingLayer(() => {
      const { data, drawings, interval } = live.current, m = moving.current;
      const legend = box.current?.parentElement?.querySelector<HTMLElement>(".legend");
      return { covered: legend ? ([...legend.children] as HTMLElement[]).map((x) => { const l = legend.offsetLeft + x.offsetLeft, t = legend.offsetTop + x.offsetTop; return [l, t, l + x.offsetWidth, t + x.offsetHeight]; }) : [], shapes: m ? drawings.map((s) => (s.id === m.id ? m : s)) : drawings, pending: pending.current, selected: picked.current, times: data.times, step: STEP[interval], intraday: !["1d", "1wk"].includes(interval) };
    }, colors);
    candles.attachPrimitive(layer);
    chart.current = { api, candles, volume, studies, markers: createSeriesMarkers(candles, []), layer, lines: new Map() };

    // A symbol or bar size that's new on screen starts without its candles, volume and lines, until there is a picture of the rest.
    let show = () => {}, finish = () => {};
    if (range.current.key !== market && matchMedia("(prefers-reduced-motion: no-preference)").matches) {
      const none = "transparent", { open, close } = live.current.data;
      const lines = studies.filter((_, i) => live.current.data.studies[i].overlay).flat().map((s) => [s, s.options().color] as const);
      candles.applyOptions({ upColor: none, downColor: none, wickUpColor: none, wickDownColor: none, priceLineColor: close.at(-1)! >= open.at(-1)! ? colors.up : colors.down });
      volume.applyOptions({ visible: false }); lines.forEach(([s]) => s.applyOptions({ color: none }));
      show = () => {
        show = () => {};
        try { finish = sweep(box.current!, api); } finally {
          candles.applyOptions({ upColor: colors.up, downColor: colors.down, wickUpColor: colors.up, wickDownColor: colors.down, priceLineColor: "" });
          volume.applyOptions({ visible: true }); lines.forEach(([s, color]) => s.applyOptions({ color }));
        }
      };
    }

    const move = (e: MouseEventParams) => setHover(e.time === undefined || e.logical === undefined ? null : Math.round(e.logical));
    api.subscribeCrosshairMove(move);
    api.timeScale().subscribeVisibleLogicalRangeChange((r) => r && live.current.onBars?.(live.current.data.times.length - Math.floor(r.from)));
    const layout = () => { let y = 0; setPaneTops(api.panes().map((x) => { const top = y; y += x.getHeight() + 1; return top; })); };
    const watch = new ResizeObserver(() => requestAnimationFrame(() => { if (chart.current?.api === api) { layout(); show(); } }));
    watch.observe(box.current!); requestAnimationFrame(() => chart.current?.api === api && layout());
    return () => { range.current.value = api.timeScale().getVisibleLogicalRange(); watch.disconnect(); finish(); chart.current = null; api.remove(); };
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
    const tint = { entry: colors.ink, stop: colors.down, target: colors.up, ai: colors.accent, alert: colors.series[3] };
    for (const l of p.lines) c.lines.set(l.id, c.candles.createPriceLine({ price: l.price, title: l.label, color: tint[l.color], lineWidth: 1, lineStyle: l.color === "entry" ? LineStyle.Solid : LineStyle.Dashed, axisLabelVisible: true }));
  }, [JSON.stringify(p.lines), shape]);

  const redraw = () => chart.current?.layer.update();
  useEffect(() => { pending.current = null; if (p.mode !== "none") setSelected(null); }, [p.mode, market]);
  useEffect(() => { setSelected(null); setTyping(null); }, [p.data.instrument.symbol]);
  useEffect(redraw, [p.drawings, p.data, p.mode, selected, shape]);
  useEffect(() => {
    if (!selected && p.mode === "none") return;
    const key = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest?.("input, textarea, select, dialog")) return;
      if (e.key === "Escape") { if (pending.current && pending.current.kind !== "measure") { pending.current = null; redraw(); } else { setSelected(null); live.current.onDrawn(); } }
      if ((e.key === "Delete" || e.key === "Backspace") && picked.current) { e.preventDefault(); live.current.onDraw(live.current.drawings.filter((s) => s.id !== picked.current)); setSelected(null); }
    };
    addEventListener("keydown", key);
    return () => removeEventListener("keydown", key);
  }, [selected, p.mode]);
  useEffect(() => {
    if (!p.focusTime || !chart.current) return;
    const i = nearest(p.focusTime);
    if (i >= 0) chart.current.api.timeScale().setVisibleLogicalRange({ from: i - 60, to: i + 60 });
  }, [p.focusTime, shape]);

  // Drag a stop loss, take profit or drawing, or put a new drawing on the chart.
  const place = (e: { clientX: number; clientY: number }) => { const r = box.current!.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; };
  const inside = (c: NonNullable<typeof chart.current>, at: { x: number; y: number }) => at.x >= 0 && at.y >= 0 && at.x < c.api.timeScale().width() && at.y < c.api.panes()[0].getHeight();
  const grab = (y: number) => { const c = chart.current; return c && live.current.mode === "none" ? live.current.lines.find((l) => l.onDrag && Math.abs((c.candles.priceToCoordinate(l.price) ?? -99) - y) < 6) : undefined; };
  /** Follows the pointer until it's let go, with the chart held still. */
  const drag = (move: (e: PointerEvent) => void, end: () => void) => {
    const c = chart.current!;
    c.api.applyOptions({ handleScroll: false, handleScale: false });
    const up = () => { removeEventListener("pointermove", move); removeEventListener("pointerup", up); removeEventListener("pointercancel", up); if (chart.current === c) c.api.applyOptions({ handleScroll: true, handleScale: true }); end(); };
    addEventListener("pointermove", move); addEventListener("pointerup", up); addEventListener("pointercancel", up);
  };
  const finish = (s: Shape) => {
    pending.current = null;
    if (s.points.length > 1 && s.points.slice(1).every((q) => q.t === s.points[0].t && q.p === s.points[0].p)) return redraw();
    if (s.kind === "text") { const c = chart.current!; setTyping({ shape: s, x: c.layer.x(s.points[0].t), y: c.layer.y(s.points[0].p) }); return live.current.onDrawn(); }
    live.current.onDraw([...live.current.drawings, s]);
    if (s.kind !== "level") { live.current.onDrawn(); setSelected(s.id); }
  };
  const draw = (e: React.PointerEvent, kind: ShapeKind) => {
    const c = chart.current!, at = place(e), q = c.layer.point(at.x, at.y, e.altKey ? undefined : live.current.data);
    if (!q) return;
    const s = pending.current, measured = s?.kind === "measure" && s.id === "done";
    if (s && !measured) { // a later click fixes the point that followed the pointer
      s.points[s.points.length - 1] = q;
      if (s.points.length < POINTS[kind]) { s.points.push({ ...q }); return redraw(); }
      if (kind === "measure") { s.id = "done"; return redraw(); }
      return finish(s);
    }
    const made: Shape = { id: `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`, kind, points: [q] };
    if (POINTS[kind] === 1) return finish(made);
    made.points.push({ ...q }); pending.current = made; redraw();
    const began = { x: e.clientX, y: e.clientY };
    const up = (ev: PointerEvent) => { // drawn in one stroke instead of with two clicks
      if (pending.current !== made || made.points.length !== 2 || Math.hypot(ev.clientX - began.x, ev.clientY - began.y) < 6) return;
      if (kind === "measure") made.id = "done"; else if (POINTS[kind] === 2) return finish(made); else made.points.push({ ...made.points[1] });
      redraw();
    };
    addEventListener("pointerup", up, { once: true });
  };
  const down = (e: React.PointerEvent) => {
    const c = chart.current;
    if (!c || e.button || !box.current!.contains(e.target as Node)) return;
    const at = place(e), { mode } = live.current;
    if (!inside(c, at)) return;
    const hold = () => { e.preventDefault(); e.stopPropagation(); (document.activeElement as HTMLElement | null)?.blur?.(); };
    if (mode !== "none") { hold(); return draw(e, mode); }
    const line = grab(at.y);
    if (line) {
      hold();
      let to = line.price;
      return drag((ev) => { const v = c.candles.coordinateToPrice(place(ev).y); if (v !== null && v > 0) { to = Number(v.toFixed(decimals(v))); c.lines.get(line.id)?.applyOptions({ price: to }); } }, () => { if (to !== line.price) line.onDrag!(to); });
    }
    const hit = c.layer.hit(at.x, at.y), s = hit && live.current.drawings.find((x) => x.id === hit.id);
    if (!hit || !s) return setSelected(null);
    hold(); setSelected(s.id);
    const was = s.points.map((q) => ({ x: c.layer.x(q.t), y: c.layer.y(q.p) }));
    drag((ev) => {
      const now = place(ev), dx = now.x - at.x, dy = now.y - at.y;
      if (!moving.current && Math.hypot(dx, dy) < 3) return;
      const points = s.points.map((q, i) => (hit.handle >= 0 && i !== hit.handle ? q : c.layer.point(was[i].x + dx, was[i].y + dy, hit.handle >= 0 && !ev.altKey ? live.current.data : undefined) ?? q));
      if (points.every((q) => q.p > 0)) { moving.current = { ...s, points }; redraw(); }
    }, () => { const m = moving.current; moving.current = null; if (m) live.current.onDraw(live.current.drawings.map((x) => (x.id === m.id ? mine(m) : x))); });
  };
  const over = (e: React.PointerEvent) => {
    const c = chart.current, at = place(e);
    if (!c) return;
    const s = pending.current;
    if (s && s.id !== "done") { const q = c.layer.point(at.x, at.y, e.altKey ? undefined : live.current.data); if (q) { s.points[s.points.length - 1] = q; redraw(); } return; }
    box.current!.style.cursor = !inside(c, at) || p.mode !== "none" ? "" : grab(at.y) ? "ns-resize" : c.layer.hit(at.x, at.y) ? "pointer" : "";
  };
  const chosen = p.drawings.find((s) => s.id === selected), edit = (change: Partial<Shape>) => p.onDraw(p.drawings.map((s) => (s.id === selected ? { ...mine(s), ...change } : s)));
  const retype = (e: React.MouseEvent) => {
    const c = chart.current, at = place(e), hit = p.mode === "none" && c?.layer.hit(at.x, at.y), s = hit && p.drawings.find((x) => x.id === hit.id);
    if (c && s && s.kind === "text") setTyping({ shape: s, x: c.layer.x(s.points[0].t), y: c.layer.y(s.points[0].p) });
  };
  const typed = (text: string) => {
    if (!typing) return;
    const rest = p.drawings.filter((s) => s.id !== typing.shape.id);
    if (text.trim()) p.onDraw([...rest, { ...mine(typing.shape), text: text.trim() }]); else if (rest.length < p.drawings.length) p.onDraw(rest);
    setTyping(null);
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
    <div className={`price-chart ${p.mode !== "none" ? "drawing" : ""}`} onPointerDownCapture={down} onPointerMoveCapture={over} onDoubleClick={retype}>
      <div className="chart-box" ref={box} role="img" aria-label={`${d.instrument.name} price chart. Last price ${price(d.close[n - 1])} ${d.instrument.currency}.`} />
      {typing && <input className="chart-typing" autoFocus defaultValue={typing.shape.text} maxLength={80} placeholder="Type, then press Enter" aria-label="Text on the chart" style={{ left: typing.x, top: typing.y }} onBlur={(e) => typed(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") e.currentTarget.blur(); if (e.key === "Escape") setTyping(null); }} />}
      {chosen && !typing && <div className="drawing-tools" role="group" aria-label="Chosen drawing">{tints(colors).map((c, i) => <button key={i} type="button" className="tint" aria-label={TINTS[i]} title={TINTS[i]} aria-pressed={(chosen.color ?? (chosen.kind === "level" ? 5 : 0)) === i} style={{ background: c }} onClick={() => edit({ color: i })} />)}
        <Button kind="ghost" small icon="trash" aria-label="Delete this drawing" title="Delete (or press the Delete key)" onClick={() => { p.onDraw(p.drawings.filter((s) => s.id !== selected)); setSelected(null); }} /></div>}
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
