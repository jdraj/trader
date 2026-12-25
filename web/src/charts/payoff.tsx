import { useId, useLayoutEffect, useRef, useState } from "react";
import { compact, money, price, signedMoney, signedPercent, tone } from "../format";
import { worth, type Kind } from "../options";

/** The round step at or above this size. */
const nice = (size: number) => { const p = 10 ** Math.floor(Math.log10(size)), f = size / p; return p * (f > 5 ? 10 : f > 2.5 ? 5 : f > 2 ? 2.5 : f > 1 ? 2 : 1); };
const H = 220, L = 50, R = 8, T = 20, B = 24;

/** What a bought option makes or loses at every price of the share: at the end, and on a day before it. */
export function Payoff({ kind, strike, paid, contracts, size, share, name, currency, iv, rate, years, day, endDay }: {
  kind: Kind; strike: number; paid: number; contracts: number; size: number; share: number; name: string; currency: string; iv: number | null; rate: number; years: number; day: string | null; endDay: string;
}) {
  const box = useRef<HTMLDivElement>(null), id = useId(), [w, setW] = useState(320), [at, setAt] = useState<number | null>(null);
  useLayoutEffect(() => { const o = new ResizeObserver(([e]) => setW(Math.max(e.contentRect.width, 220))); o.observe(box.current!); return () => o.disconnect(); }, []);
  const even = strike + (kind === "call" ? paid : -paid), units = contracts * size;
  const reach = Math.max(share * Math.min(2 * (iv ?? 0.4) * Math.sqrt(Math.max(years, 1 / 365)), 0.8), Math.abs(even - share) * 1.5, Math.abs(strike - share) * 1.2, share * 0.03);
  const from = Math.max(share - reach, 0), to = share + reach;
  const atEnd = (s: number) => (worth(kind, s, strike, 0, rate, iv ?? 0) - paid) * units;
  const onDay = (s: number) => (worth(kind, s, strike, years, rate, iv!) - paid) * units;
  const top = Math.max(atEnd(from), atEnd(to), units * paid * 0.5), low = -units * paid * 1.12, high = top * 1.08;
  const x = (s: number) => L + ((s - from) / (to - from)) * (w - L - R), y = (v: number) => T + ((high - v) / (high - low)) * (H - T - B);
  const spots = [...Array.from({ length: 61 }, (_, i) => from + ((to - from) * i) / 60), strike, even].filter((s) => s >= from && s <= to).sort((a, b) => a - b);
  const path = (f: (s: number) => number) => spots.map((s, i) => `${i ? "L" : "M"}${x(s).toFixed(1)},${y(f(s)).toFixed(1)}`).join("");
  const end = path(atEnd), area = `${end}L${x(to)},${y(0)}L${x(from)},${y(0)}Z`, soon = day && iv ? path(onDay) : null;
  const step = nice((high - low) / 6), marks: number[] = []; for (let v = Math.ceil(low / step) * step; v <= high; v += step) marks.push(v);
  const wide = nice((to - from) / 6), ticks: number[] = []; for (let v = Math.ceil(from / wide) * wide; v <= to; v += wide) if (x(v) > L + 12 && x(v) < w - 20) ticks.push(v);
  const spot = at ?? share, move = (clientX: number) => { const r = box.current!.getBoundingClientRect(); setAt(Math.min(Math.max(from + ((clientX - r.left - L) / (w - L - R)) * (to - from), from), to)); };
  const nudge = (d: number) => setAt(Math.min(Math.max(spot + (d * (to - from)) / 60, from), to));
  const said = (v: number) => <b className={tone(v)}>{signedMoney(v, currency)}</b>;
  return <figure className="payoff" aria-label="What you could gain or lose">
    <figcaption><span className="payoff-at">If {name} is at <b>{price(Number(spot.toPrecision(5)))}</b> <small>{at === null ? "now" : signedPercent((spot / share - 1) * 100, 1)}</small></span>
      <span><i style={{ background: "var(--ink)" }} />On {endDay} {said(atEnd(spot))}</span>
      {soon && <span><i className="dashes" />{day} {said(onDay(spot))}</span>}</figcaption>
    <div ref={box} role="slider" tabIndex={0} aria-label={`Price of ${name}`} aria-valuemin={Math.round(from)} aria-valuemax={Math.round(to)} aria-valuenow={Math.round(spot)} aria-valuetext={`${price(Number(spot.toPrecision(5)))}: ${money(atEnd(spot), currency)} on ${endDay}`}
      onPointerMove={(e) => move(e.clientX)} onPointerDown={(e) => move(e.clientX)} onPointerLeave={() => setAt(null)} onBlur={() => setAt(null)}
      onKeyDown={(e) => { const d = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1 }[e.key]; if (d) { e.preventDefault(); nudge(d); } }}>
      <svg width={w} height={H} aria-hidden="true">
        <defs><clipPath id={`${id}u`}><rect x={L} y={T} width={w - L - R} height={y(0) - T} /></clipPath><clipPath id={`${id}d`}><rect x={L} y={y(0)} width={w - L - R} height={H - B - y(0)} /></clipPath></defs>
        {marks.map((v) => <g key={v}><line x1={L} x2={w - R} y1={y(v)} y2={y(v)} stroke={Math.abs(v) < step / 1e6 ? "var(--line-strong)" : "var(--grid)"} /><text x={L - 6} y={y(v) + 4} textAnchor="end">{Math.abs(v) < step / 1e6 ? "0" : compact(v)}</text></g>)}
        {ticks.map((v) => <text key={v} x={x(v)} y={H - 7} textAnchor="middle">{Number(v.toPrecision(6))}</text>)}
        <path d={area} fill="var(--up)" opacity=".22" clipPath={`url(#${id}u)`} /><path d={area} fill="var(--down)" opacity=".22" clipPath={`url(#${id}d)`} />
        <line x1={x(share)} x2={x(share)} y1={T} y2={H - B} stroke="var(--line-strong)" strokeDasharray="2 3" />
        <text x={x(share)} y={12} textAnchor="middle">Now {price(Number(share.toPrecision(5)))}</text>
        {soon && <path d={soon} fill="none" stroke="var(--series-1)" strokeWidth="2" strokeDasharray="5 4" />}
        <path d={end} fill="none" stroke="var(--ink)" strokeWidth="2" strokeLinejoin="round" />
        {even > from && even < to && <circle cx={x(even)} cy={y(0)} r="4.5" fill="var(--ink)" stroke="var(--panel)" strokeWidth="2" />}
        {at !== null && <><line x1={x(at)} x2={x(at)} y1={T} y2={H - B} stroke="var(--muted)" />{soon && <circle cx={x(at)} cy={y(onDay(at))} r="4" fill="var(--series-1)" stroke="var(--panel)" strokeWidth="2" />}<circle cx={x(at)} cy={y(atEnd(at))} r="4" fill="var(--ink)" stroke="var(--panel)" strokeWidth="2" /></>}
      </svg></div>
  </figure>;
}
