import { CandlestickSeries, HistogramSeries, createChart, type UTCTimestamp } from "lightweight-charts";
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { compact, percent, price, signedPercent, tone } from "../format";
import type { MapShare, WorldItem } from "../types";
import { chartOptions, palette } from "./theme";
import { LAND } from "./world";

/** The drawn size of an element, so shapes can be laid out in real pixels. */
function useWidth() {
  const ref = useRef<HTMLDivElement>(null), [w, setW] = useState(0);
  useLayoutEffect(() => { const o = new ResizeObserver(([e]) => setW(e.contentRect.width)); o.observe(ref.current!); return () => o.disconnect(); }, []);
  return [ref, w] as const;
}
/** Round steps that cover a range and always include zero when it is inside. */
export function ticks(lo: number, hi: number, about = 4) {
  const raw = (hi - lo || 1) / about, mag = 10 ** Math.floor(Math.log10(raw)), step = [1, 2, 2.5, 5, 10].map((k) => k * mag).find((s) => s >= raw)!;
  const out: number[] = [];
  for (let v = Math.ceil(lo / step - 1e-9) * step; v <= hi + step * 1e-6; v += step) out.push(Math.abs(v) < step / 1e6 ? 0 : v);
  return out;
}
/** Colour for a rise or fall. `full` is the move that gets the strongest colour. */
export const heat = (v: number | null, full: number) => (v == null || Math.abs(v) < full / 200 ? "var(--raised)" : `color-mix(in oklab, var(--${v > 0 ? "up" : "down"}) ${Math.round(16 + 54 * Math.min(1, Math.abs(v) / full))}%, var(--panel))`);

export interface Bar { name: string; color: string }
/** Groups of bars, one group per year or quarter. Losses go below the zero line. */
export function GroupBars({ groups, bars, height = 210, label }: { groups: { label: string; values: (number | null)[] }[]; bars: Bar[]; height?: number; label: string }) {
  const [tip, setTip] = useState<number | null>(null);
  const all = groups.flatMap((g) => g.values).filter((v): v is number => v != null), top = Math.max(...all, 0), low = Math.min(...all, 0);
  const marks = ticks(low, top), hi = Math.max(top, marks.at(-1) ?? 0), lo = Math.min(low, marks[0] ?? 0), y = (v: number) => (100 * (hi - v)) / (hi - lo || 1);
  const every = groups.length > 6 && groups[0].label.length > 4 ? 3 : 1; // longer labels need more room
  const at = tip === null ? groups.length - 1 : tip;
  return (
    <figure className="group-bars" aria-label={label} onMouseLeave={() => setTip(null)}>
      <figcaption>{bars.map((b, i) => <span key={b.name}><i style={{ background: b.color }} />{b.name}<b>{groups[at]?.values[i] == null ? "n/a" : compact(groups[at].values[i]!)}</b></span>)}<time>{groups[at]?.label}</time></figcaption>
      <div className="gb-plot" style={{ height }}>
        {marks.map((m) => <div key={m} className={`gb-line ${m === 0 ? "zero" : ""}`} style={{ top: `${y(m)}%` }}><span>{compact(m)}</span></div>)}
        <div className="gb-groups">{groups.map((g, n) => <div key={g.label} className={tip === n ? "on" : ""} onMouseEnter={() => setTip(n)} title={g.label}>
          {g.values.map((v, i) => <div key={i} className="gb-slot">{v != null && <span style={{ background: bars[i].color, top: `${y(Math.max(v, 0))}%`, height: `max(2px, ${(100 * Math.abs(v)) / (hi - lo || 1)}%)`, borderRadius: v >= 0 ? "3px 3px 0 0" : "0 0 3px 3px" }} />}</div>)}</div>)}</div>
      </div>
      <div className="gb-axis">{groups.map((g, n) => <span key={g.label}>{(groups.length - 1 - n) % every === 0 && g.label}</span>)}</div>
    </figure>
  );
}

/** Where a value sits between the low, middle and high of its sector. */
export function RangeBar({ value, range }: { value: number; range: number[] }) {
  const [lo, mid, hi] = range, span = hi - lo || 1, x = (v: number) => Math.min(100, Math.max(0, (100 * (v - lo)) / span));
  return <div className="range-bar" aria-hidden="true"><em style={{ left: `${x(mid)}%` }} /><b style={{ left: `${x(value)}%` }} /></div>;
}

interface Box { x: number; y: number; w: number; h: number }
/** Squarified treemap: areas in proportion, shapes as close to square as they get. Values must be sorted, largest first. */
function squarify(values: number[], box: Box): Box[] {
  const out: Box[] = [], scale = (box.w * box.h) / (values.reduce((a, b) => a + b, 0) || 1), areas = values.map((v) => v * scale);
  let { x, y, w, h } = box, i = 0;
  while (i < areas.length) {
    const side = Math.min(w, h), worst = (row: number[]) => { const s = row.reduce((a, b) => a + b, 0); return Math.max((side * side * row[0]) / (s * s), (s * s) / (side * side * row.at(-1)!)); };
    const row = [areas[i]];
    while (i + row.length < areas.length && worst([...row, areas[i + row.length]]) <= worst(row)) row.push(areas[i + row.length]);
    const thick = row.reduce((a, b) => a + b, 0) / (side || 1);
    let at = 0;
    for (const a of row) { const len = a / (thick || 1); out.push(w >= h ? { x, y: y + at, w: thick, h: len } : { x: x + at, y, w: len, h: thick }); at += len; }
    if (w >= h) { x += thick; w -= thick; } else { y += thick; h -= thick; }
    i += row.length;
  }
  return out;
}

/** Bursa codes are numbers that few people know by heart, so its map shows names. */
const shortName = (name: string) => name.replace(/\b(Berhad|Bhd|Holdings|Group|Corporation)\b\.?/gi, "").replace(/\s+/g, " ").trim();

export function Treemap({ shares, period, full, size, height, onPick }: { shares: MapShare[]; period: keyof MapShare; full: number; size: string; height: number; onPick: (symbol: string) => void }) {
  const [ref, width] = useWidth(), [tip, setTip] = useState<{ s: MapShare; x: number; y: number } | null>(null);
  const sectors = useMemo(() => {
    const by = new Map<string, MapShare[]>();
    for (const s of shares) by.set(s.sector, [...(by.get(s.sector) ?? []), s]);
    const list = [...by].map(([name, items]) => ({ name, items, total: items.reduce((a, s) => a + s.size, 0) })).sort((a, b) => b.total - a.total);
    if (width < 50) return [];
    const boxes = squarify(list.map((s) => s.total), { x: 0, y: 0, w: width, h: height });
    return list.map((s, i) => {
      const b = boxes[i], head = b.h > 40 && b.w > 50 ? 18 : 0;
      return { ...s, box: b, head, tiles: squarify(s.items.map((x) => x.size), { x: 0, y: 0, w: Math.max(1, b.w - 2), h: Math.max(1, b.h - head - 2) }) };
    });
  }, [shares, width, height]);
  return (
    <div className="treemap" ref={ref} style={{ height }} onMouseLeave={() => setTip(null)}>
      {sectors.map((s) => <section key={s.name} aria-label={s.name} style={{ left: s.box.x, top: s.box.y, width: s.box.w, height: s.box.h }}>
        {s.head > 0 && <h4>{s.name}</h4>}
        {s.items.map((x, i) => { const t = s.tiles[i], v = x[period] as number | null; return (
          <button key={x.symbol} type="button" tabIndex={-1} aria-label={`${x.name}, ${signedPercent(v, 1)}`} style={{ left: t.x, top: t.y + s.head, width: Math.max(0, t.w - 1), height: Math.max(0, t.h - 1), background: heat(v, full) }}
            onMouseEnter={() => setTip({ s: x, x: s.box.x + t.x + t.w / 2, y: s.box.y + s.head + t.y })} onClick={() => onPick(x.symbol)}>
            {t.w > 40 && t.h > 20 && (x.symbol.endsWith(".KL") && t.w > 64 && t.h > 34
              ? <b className="named" style={{ fontSize: Math.min(16, Math.max(11, t.w / 9)) }}>{shortName(x.name)}</b>
              : <b style={{ fontSize: Math.min(20, Math.max(10, Math.min(t.w / 5, t.h / 3))) }}>{t.w < 8 * x.symbol.length ? "" : x.symbol.replace(".KL", "")}</b>)}{t.w > 46 && t.h > 36 && <span>{signedPercent(v, 1)}</span>}</button>); })}
      </section>)}
      {tip && <div className="map-tip" style={{ left: Math.min(Math.max(tip.x, 120), Math.max(120, width - 120)), top: Math.max(tip.y - 8, 66) }}><b>{tip.s.name}</b><span>{tip.s.symbol}, {tip.s.sector}</span><span>{signedPercent(tip.s[period] as number | null, 1)}. {size}: {compact(tip.s.size)}</span></div>}
    </div>
  );
}

/** Each dot is a company: how fast it grows against how much it costs. */
export function ValueScatter({ shares, picked, onPick, height = 330 }: { shares: MapShare[]; picked: string | null; onPick: (symbol: string) => void; height?: number }) {
  const [ref, width] = useWidth(), [tip, setTip] = useState<MapShare | null>(null);
  const X = [-20, 60], Y = [5, 80], L = 40, B = 26, T = 8, w = Math.max(1, width - L - 20), h = height - B - T;
  const x = (v: number) => L + (w * (v - X[0])) / (X[1] - X[0]), y = (v: number) => T + h * (1 - Math.log(v / Y[0]) / Math.log(Y[1] / Y[0]));
  const dots = useMemo(() => shares.filter((s) => s.pe != null && s.revenue_growth != null && s.pe >= Y[0] && s.pe <= Y[1] && s.revenue_growth >= X[0] && s.revenue_growth <= X[1]), [shares]);
  const r = (s: MapShare) => 4 + Math.min(12, Math.sqrt(s.size / 1e12) * 6);
  const named = useMemo(() => { // the largest companies, skipping a name that would cover another
    const out: MapShare[] = [];
    for (const s of dots.filter((d) => d.size > 5e11)) if (!out.some((o) => Math.abs(x(o.revenue_growth!) - x(s.revenue_growth!)) < 44 && Math.abs(y(o.pe!) - r(o) - y(s.pe!) + r(s)) < 14)) out.push(s);
    return out;
  }, [dots, width]);
  const usable = shares.filter((s) => s.pe != null && s.revenue_growth != null).length;
  return (
    <div className="scatter" ref={ref} style={{ height }} onMouseLeave={() => setTip(null)}>
      <svg width={width} height={height} role="img" aria-label="Price to earnings against revenue growth">
        {[5, 10, 20, 40, 80].map((v) => <g key={v}><line x1={L} x2={L + w} y1={y(v)} y2={y(v)} className="grid" /><text x={L - 7} y={y(v) + 4} textAnchor="end">{v}</text></g>)}
        {[-20, 0, 20, 40, 60].map((v) => <g key={v}><line x1={x(v)} x2={x(v)} y1={T} y2={T + h} className={v === 0 ? "grid zero" : "grid"} /><text x={x(v)} y={height - 8} textAnchor="middle">{percent(v, 0)}</text></g>)}
        {dots.map((s) => <circle key={s.symbol} cx={x(s.revenue_growth!)} cy={y(s.pe!)} r={r(s)} className={s.symbol === picked ? "on" : ""} onMouseEnter={() => setTip(s)} onClick={() => onPick(s.symbol)} />)}
        {named.map((s) => <text key={s.symbol} x={x(s.revenue_growth!)} y={y(s.pe!) - r(s) - 3} textAnchor="middle" className="name">{s.symbol}</text>)}
      </svg>
      {tip && <div className="map-tip" style={{ left: Math.min(Math.max(x(tip.revenue_growth!), 120), Math.max(120, width - 120)), top: Math.max(y(tip.pe!) - r(tip) - 6, 66) }}><b>{tip.name}</b><span>Price to earnings {tip.pe!.toFixed(1)}</span><span>Revenue {signedPercent(tip.revenue_growth, 1)} in a year</span></div>}
      <small className="muted">{dots.length} of {usable} companies fit on this chart. Up is more expensive, right is growing faster, and larger dots are larger companies.</small>
    </div>
  );
}

/** Daily candles with volume, for a side panel. */
export function MiniCandles({ bars, theme, height = 210 }: { bars: { time: number; open: number; high: number; low: number; close: number; volume: number }[]; theme: string; height?: number }) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const p = palette(false), api = createChart(box.current!, { ...chartOptions(p), handleScroll: false, handleScale: false, localization: { priceFormatter: (v: number) => price(v) } });
    api.applyOptions({ layout: { attributionLogo: false }, grid: { vertLines: { visible: false } } }); // credited on the main chart and in Settings
    const c = api.addSeries(CandlestickSeries, { upColor: p.up, downColor: p.down, wickUpColor: p.up, wickDownColor: p.down, borderVisible: false, priceLineVisible: false });
    c.setData(bars.map((b) => ({ ...b, time: b.time as UTCTimestamp })));
    if (bars.some((b) => b.volume > 0)) {
      const v = api.addSeries(HistogramSeries, { priceScaleId: "v", priceLineVisible: false, lastValueVisible: false, priceFormat: { type: "volume" } });
      v.setData(bars.map((b) => ({ time: b.time as UTCTimestamp, value: b.volume, color: (b.close >= b.open ? p.up : p.down) + "88" })));
      api.priceScale("v").applyOptions({ scaleMargins: { top: 0.76, bottom: 0 } }); c.priceScale().applyOptions({ scaleMargins: { top: 0.06, bottom: 0.28 } });
    }
    api.timeScale().fitContent(); api.timeScale().subscribeSizeChange(() => api.timeScale().fitContent());
    return () => api.remove();
  }, [bars, theme]);
  return <div className="plot" style={{ height }}><div ref={box} className="chart-box" /></div>;
}

const COLS = LAND[0].length * 4, ROWS = LAND.length;
const DOTS = LAND.flatMap((row, y) => [...row].flatMap((h, i) => [0, 1, 2, 3].filter((b) => (parseInt(h, 16) >> (3 - b)) & 1).map((b) => `M${i * 4 + b + 0.5} ${y + 0.5}h0`))).join("");
/** Which side of its dot a label goes, so that neighbours don't cover each other. */
const SIDE: Record<string, "l" | "r" | "t" | "b"> = { "^IXIC": "l", "^DJI": "l", "^GSPTSE": "t", "^GSPC": "r", "^FTSE": "l", "^GDAXI": "r", "^FCHI": "b", "^KS11": "t", "^N225": "r", "000001.SS": "l", "^TWII": "r", "^HSI": "b", "^KLSE": "l", "^STI": "b", "^BSESN": "l", "^AXJO": "b", "^BVSP": "r" };
export function WorldMap({ items, picked, onPick }: { items: WorldItem[]; picked: string; onPick: (symbol: string) => void }) {
  return (
    <div className="world"><div style={{ aspectRatio: `${COLS} / ${ROWS}` }}>
      <svg viewBox={`0 0 ${COLS} ${ROWS}`} aria-hidden="true"><path d={DOTS} /></svg>
      {items.filter((i) => i.at).map((i) => { const [lat, lon] = i.at!; return (
        <button key={i.symbol} type="button" className={SIDE[i.symbol] ?? "r"} aria-pressed={i.symbol === picked} style={{ left: `${(100 * (lon + 171.25)) / 2.5 / COLS}%`, top: `${(100 * (79.25 - lat)) / 2.5 / ROWS}%` }} onClick={() => onPick(i.symbol)}>
          <i className={tone(i.change_percent)} /><span><b>{i.name.split(",")[0]}</b><small className={tone(i.change_percent)}>{signedPercent(i.change_percent)}</small></span></button>); })}
    </div></div>
  );
}

export const Card = ({ title, info, end, children, className = "" }: { title: ReactNode; info?: ReactNode; end?: ReactNode; children: ReactNode; className?: string }) => (
  <section className={`panel card ${className}`}><header><h2>{title} {info}</h2>{end}</header>{children}</section>
);
