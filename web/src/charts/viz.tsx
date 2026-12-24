import { AreaSeries, LineSeries, LineStyle, LineType, createChart, type UTCTimestamp } from "lightweight-charts";
import { useEffect, useMemo, useRef, useState } from "react";
import { chartDate, compact, money, percent, signedMoney, signedPercent } from "../format";
import type { Point, Trade } from "../types";
import { chartOptions, palette } from "./theme";

export interface Line { name: string; color: string; points: Point[]; area?: boolean; dashed?: boolean; step?: boolean }
/** Lines over time with a crosshair readout. `split` marks where the unseen period starts. */
export function TimeChart({ lines, theme, height = 240, format, split, label, intraday }: { lines: Line[]; theme: string; height?: number; format: (v: number) => string; split?: number | null; label: string; intraday?: boolean }) {
  const box = useRef<HTMLDivElement>(null), fmt = useRef(format);
  fmt.current = format;
  const [at, setAt] = useState<{ time: number; values: (number | undefined)[] } | null>(null);
  const [splitX, setSplitX] = useState<number | null>(null);
  useEffect(() => {
    const p = palette(false), api = createChart(box.current!, { ...chartOptions(p), localization: { priceFormatter: (v: number) => fmt.current(v) }, handleScroll: false, handleScale: false });
    api.timeScale().applyOptions({ timeVisible: !!intraday, fixLeftEdge: true, fixRightEdge: true, minBarSpacing: 0.01 });
    api.applyOptions({ grid: { vertLines: { visible: false } }, layout: { attributionLogo: false } }); // credited on the main chart and in Settings
    const series = lines.map((l) => {
      const common = { priceLineVisible: false, lastValueVisible: false, lineWidth: 2 as const };
      const s = l.area
        ? api.addSeries(AreaSeries, { ...common, lineColor: l.color, topColor: l.color + "30", bottomColor: l.color + "08", invertFilledArea: l.points.every((x) => x.value <= 0) })
        : api.addSeries(LineSeries, { ...common, color: l.color, lineStyle: l.dashed ? LineStyle.Dashed : LineStyle.Solid, lineType: l.step ? LineType.WithSteps : LineType.Simple });
      const seen = new Map(l.points.map((x) => [Math.floor(x.time), x.value]));
      s.setData([...seen].map(([time, value]) => ({ time: time as UTCTimestamp, value })));
      return s;
    });
    const place = () => {
      if (!split) return setSplitX(null);
      const near = lines[0].points.find((x) => x.time >= split);
      setSplitX(near ? api.timeScale().timeToCoordinate(near.time as UTCTimestamp) : null);
    };
    if (lines.every((l) => l.area)) api.priceScale("right").applyOptions({ scaleMargins: { top: 0.08, bottom: 0.08 } });
    api.timeScale().fitContent();
    api.subscribeCrosshairMove((e) => setAt(e.time === undefined ? null : { time: e.time as number, values: series.map((s) => (e.seriesData.get(s) as any)?.value) }));
    api.timeScale().subscribeVisibleLogicalRangeChange(place); api.timeScale().subscribeSizeChange(() => { api.timeScale().fitContent(); place(); });
    requestAnimationFrame(() => box.current && place());
    return () => api.remove();
  }, [lines, theme, split]);
  const last = lines.map((l) => l.points.at(-1)?.value);
  return (
    <figure className="time-chart" aria-label={label}>
      <figcaption>{lines.map((l, i) => <span key={l.name}><i style={{ background: l.color }} />{l.name}<b>{(at?.values[i] ?? last[i]) === undefined ? "" : format((at?.values[i] ?? last[i])!)}</b></span>)}
        <time>{at ? chartDate(at.time, intraday) : ""}</time></figcaption>
      <div className="plot" style={{ height }}><div ref={box} className="chart-box" />
        {splitX !== null && <div className="split" style={{ left: splitX }}><span>Unseen period</span></div>}</div>
    </figure>
  );
}

export function Sparkline({ values, up }: { values: number[]; up: boolean }) {
  if (values.length < 2) return <svg className="spark" />;
  const lo = Math.min(...values), span = Math.max(...values) - lo || 1;
  const d = values.map((v, i) => `${i ? "L" : "M"}${(i / (values.length - 1)) * 58 + 1},${21 - ((v - lo) / span) * 18}`).join("");
  return <svg className={`spark ${up ? "up" : "down"}`} viewBox="0 0 60 24" aria-hidden="true"><path d={d} /></svg>;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
/** Every month's return. Colour shows direction and size; the number is always printed too. */
export function MonthHeatmap({ months }: { months: { month: string; value: number }[] }) {
  const years = useMemo(() => {
    const m = new Map<string, (number | undefined)[]>();
    for (const x of months) { const [y, mo] = x.month.split("-"); if (!m.has(y)) m.set(y, Array(12).fill(undefined)); m.get(y)![+mo - 1] = x.value; }
    return [...m].reverse();
  }, [months]);
  const sizes = months.map((m) => Math.abs(m.value)).sort((a, b) => a - b);
  const top = Math.max(1, sizes[Math.floor(sizes.length * 0.9)] ?? 1);
  return (
    <div className="table-wrap" tabIndex={0} role="region" aria-label="Monthly returns"><table className="heatmap">
      <thead><tr><th>Year</th>{MONTHS.map((m) => <th key={m} className="num">{m}</th>)}<th className="num">Total</th></tr></thead>
      <tbody>{years.map(([y, row]) => <tr key={y}><th scope="row">{y}</th>{row.map((v, i) => <td key={i}>{v !== undefined &&
        <span title={`${MONTHS[i]} ${y}: ${signedPercent(v)}`} style={{ background: Math.abs(v) < 0.05 ? "var(--raised)" : `color-mix(in oklab, var(--${v > 0 ? "up" : "down"}) ${Math.round(14 + 46 * Math.min(1, Math.abs(v) / top))}%, var(--panel))` }}>{signedPercent(v, 1)}</span>}</td>)}
        <td className="num"><b>{signedPercent(100 * (row.reduce<number>((a, v) => a * (1 + (v ?? 0) / 100), 1) - 1), 1)}</b></td></tr>)}</tbody>
    </table></div>
  );
}

/** How trade results are spread: many small losses and a few big wins look very different from the reverse. */
export function TradeHistogram({ trades }: { trades: Trade[] }) {
  const [tip, setTip] = useState<number | null>(null);
  const bins = useMemo(() => {
    const v = trades.map((t) => t.return_percent), reach = Math.max(...v.map(Math.abs), 0.1);
    const raw = reach / 8, mag = 10 ** Math.floor(Math.log10(raw)), step = [1, 2, 2.5, 5, 10].map((k) => k * mag).find((s) => s >= raw)!;
    const lo = Math.floor(Math.min(...v, 0) / step), hi = Math.max(Math.ceil(Math.max(...v, 0) / step), lo + 1);
    return Array.from({ length: hi - lo }, (_, i) => { const from = (lo + i) * step, to = from + step; return { from, to, n: v.filter((x) => x >= from && (x < to || (i === hi - lo - 1 && x <= to))).length }; });
  }, [trades]);
  const max = Math.max(...bins.map((b) => b.n)), w = 100 / bins.length, step = bins[0].to - bins[0].from, digits = [0, 1, 2].find((d) => Math.abs(step * 10 ** d - Math.round(step * 10 ** d)) < 1e-6) ?? 3;
  return (
    <figure className="histogram" aria-label="Spread of trade results">
      <div className="bars" onMouseLeave={() => setTip(null)}>{bins.map((b, i) => (
        <div key={i} className="slot" style={{ width: `${w}%` }} onMouseEnter={() => setTip(i)}>
          {b.n > 0 && <span className="cap">{b.n}</span>}<div className={b.from >= 0 ? "up" : "down"} style={{ height: `${(82 * b.n) / max}%` }} /></div>))}
        {tip !== null && <div className="bar-tip" style={{ left: `${Math.min(Math.max((tip + 0.5) * w, 18), 82)}%` }}><b>{bins[tip].n} {bins[tip].n === 1 ? "trade" : "trades"}</b> between {percent(bins[tip].from, digits)} and {percent(bins[tip].to, digits)}</div>}
      </div>
      <div className="axis">{bins.map((b, i) => <span key={i} style={{ left: `${i * w}%` }}>{(bins.length < 10 || i % 2 === 0) && percent(b.from, digits)}</span>)}</div>
    </figure>
  );
}

/** Where an account's money sits right now. */
export function Allocation({ parts, currency }: { parts: { name: string; value: number }[]; currency: string }) {
  const sorted = [...parts].sort((a, b) => b.value - a.value), shown = sorted.slice(0, 5), rest = sorted.slice(5).reduce((a, p) => a + p.value, 0);
  const all = rest > 0 ? [...shown, { name: "Other", value: rest }] : shown, total = all.reduce((a, p) => a + p.value, 0) || 1;
  const color = (name: string, i: number) => (name === "Cash" ? "var(--neutral)" : name === "Other" ? "var(--muted)" : `var(--series-${(all.filter((x) => x.name !== "Cash" && x.name !== "Other").findIndex((x) => x.name === all[i].name) % 5) + 1})`);
  return (
    <div className="allocation"><div className="stack">{all.map((p, i) => p.value > 0 && <span key={p.name} title={`${p.name}: ${money(p.value, currency)}`} style={{ flexGrow: p.value / total, background: color(p.name, i) }} />)}</div>
      <ul>{all.map((p, i) => <li key={p.name}><i style={{ background: color(p.name, i) }} />{p.name}<b>{percent((100 * p.value) / total, 1)}</b><span>{money(p.value, currency)}</span></li>)}</ul></div>
  );
}

/** Profit and loss of each closed trade in order. */
export function ResultBars({ items, currency }: { items: { label: string; value: number }[]; currency: string }) {
  const [tip, setTip] = useState<number | null>(null);
  const max = Math.max(...items.map((x) => Math.abs(x.value)), 0.01);
  return (
    <figure className="results" aria-label="Result of each closed trade" onMouseLeave={() => setTip(null)}>
      <span className="scale">{compact(max)}</span><span className="scale low">{compact(-max)}</span>
      <div className="track">{items.map((x, i) => <div key={i} className="slot" onMouseEnter={() => setTip(i)}><div className={x.value >= 0 ? "up" : "down"} style={x.value >= 0 ? { bottom: "50%", height: `${(48 * x.value) / max}%` } : { top: "50%", height: `${(48 * -x.value) / max}%` }} /></div>)}</div>
      <figcaption>{tip === null ? `Last ${items.length} closed trades, oldest first` : <>{items[tip].label} <b>{signedMoney(items[tip].value, currency)}</b></>}</figcaption>
    </figure>
  );
}
