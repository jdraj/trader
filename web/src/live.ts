import { useEffect, useRef, useSyncExternalStore } from "react";
import { api } from "./api";
import { toChartTime } from "./format";
import type { ChartData } from "./types";

export interface Tick { price: number; change_percent: number | null; time: number | null; source: string; late: boolean }
export interface Bar { time: number; open: number; high: number; low: number; close: number }

const needed = new Map<string, number>(), heard = new Set<() => void>();
let ticks: Record<string, Tick> = {}, timer: number | undefined;

/** One request a second for every price on the page. The server is on this computer, so it costs next to nothing. */
async function look() {
  if (!document.hidden && needed.size) {
    try {
      const now = await api<Record<string, Tick>>("live", "POST", { symbols: [...needed.keys()].slice(0, 200) });
      for (const s in now) { const a = ticks[s], b = now[s]; if (a && a.price === b.price && a.time === b.time && a.change_percent === b.change_percent && a.late === b.late) now[s] = a; }
      ticks = now;
      heard.forEach((f) => f());
    } catch { /* the page already says so when the server is gone */ }
  }
  timer = needed.size ? window.setTimeout(look, 1000) : undefined;
}
function follow(symbol: string) {
  needed.set(symbol, (needed.get(symbol) ?? 0) + 1);
  timer ??= window.setTimeout(look, 50);
  return () => { const n = needed.get(symbol)! - 1; if (n) needed.set(symbol, n); else needed.delete(symbol); };
}
const listen = (f: () => void) => { heard.add(f); return () => { heard.delete(f); }; };

/** The live price of a symbol, or nothing while there isn't one. */
export function useTick(symbol: string | undefined): Tick | undefined {
  useEffect(() => (symbol ? follow(symbol) : undefined), [symbol]);
  return useSyncExternalStore(listen, () => (symbol ? ticks[symbol] : undefined));
}

const STEP: Record<string, number> = { "1m": 60, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "1d": 86400, "1wk": 604800 };

/** The chart's newest bar with the live price in it, or the next bar once its time has come. */
export function nextBar(data: ChartData, interval: string, tick: Tick, before: Bar | null): Bar | null {
  const n = data.times.length - 1, last = data.times[n], step = STEP[interval], p = tick.price;
  const at = tick.time ? toChartTime(tick.time, data.instrument.timezone) : last;
  const day = interval === "1d" || interval === "1wk" ? Math.floor(at / 86400) * 86400 : at;
  if (day < last) return null; // the downloaded bars are newer than this trade
  const time = last + Math.floor((day - last) / step) * step, old = before?.time === time ? before : null;
  if (time === last) return { time, open: data.open[n], high: Math.max(data.high[n], p, old?.high ?? p), low: Math.min(data.low[n], p, old?.low ?? p), close: p };
  return { time, open: old?.open ?? p, high: Math.max(p, old?.high ?? p), low: Math.min(p, old?.low ?? p), close: p };
}

export function useLiveBar(data: ChartData | undefined, interval: string, tick: Tick | undefined): Bar | null {
  const kept = useRef<{ key: string; bar: Bar | null }>({ key: "", bar: null }), key = `${data?.instrument.symbol}|${interval}`;
  if (kept.current.key !== key) kept.current = { key, bar: null };
  if (data?.times.length && tick) {
    const bar = nextBar(data, interval, tick, kept.current.bar), old = kept.current.bar;
    if (!bar || !old || (["time", "open", "high", "low", "close"] as const).some((k) => bar[k] !== old[k])) kept.current.bar = bar;
  } else kept.current.bar = null;
  return kept.current.bar;
}
