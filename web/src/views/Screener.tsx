import { useEffect, useMemo, useState } from "react";
import { api, usePolled } from "../api";
import { compact, day, percent, price, signedPercent, tone } from "../format";
import { NeedsBrain } from "../panels/Brain";
import { attempt, useApp } from "../store";
import type { Screen, ScreenField, ScreenOptions, ScreenRow, ScreenRule } from "../types";
import { Button, Icon, Info, NumberInput, Select, Switch, Table, type Column } from "../ui";

const rule = (field: string, side: "min" | "max", value: number): ScreenRule => ({ field, side, value });
const START: [string, string, Partial<Screen>][] = [
  ["Growing at a fair price", "Revenue up, profitable, and not expensive", { market: "US", rules: [rule("revenue_growth", "min", 10), rule("net_margin", "min", 10), rule("pe", "max", 25)] }],
  ["Low debt, rising profit", "Little borrowed and more earned than last year", { market: "US", rules: [rule("debt_to_equity", "max", 0.5), rule("profit_growth", "min", 10), rule("return_on_equity", "min", 15)] }],
  ["Good companies on sale", "Profitable, but well below last year's high", { market: "US", rules: [rule("return_on_equity", "min", 15), rule("net_margin", "min", 10), rule("from_1y_high", "max", -25)] }],
  ["Strong trends", "Among the strongest of the year and still rising", { market: "US", rules: [rule("strength_rank", "min", 85), rule("above_200_day", "min", 0), rule("from_1y_high", "min", -10)] }],
  ["Bursa, strong trends", "The same, for Bursa Malaysia", { market: "Bursa Malaysia", rules: [rule("strength_rank", "min", 80), rule("above_200_day", "min", 0)] }],
  ["Bursa, fallen hard", "Fell fast lately. Some bounce, some keep falling", { market: "Bursa Malaysia", rules: [rule("rsi_14", "max", 35), rule("change_1m", "max", -8)] }],
];
const ALWAYS: Record<string, string[]> = { US: ["price", "change_1d", "market_value", "pe", "revenue_growth", "net_margin", "debt_to_equity", "change_1y"], other: ["price", "change_1d", "change_1m", "change_1y", "above_200_day", "strength_rank", "volatility"] };
const text = (f: ScreenField, v: number | null) => (v == null ? "n/a" : f.name === "price" ? price(v) : f.unit === "bn" ? compact(v) : f.name.startsWith("change") || f.name.endsWith("growth") || f.name === "above_200_day" ? signedPercent(v, 1) : f.unit === "%" ? percent(v, 1) : v.toFixed(f.name === "strength_rank" || f.name === "rsi_14" ? 0 : 2));

function Screening({ o }: { o: ScreenOptions }) {
  const s = useApp(), q = s.screen, set = (p: Partial<Screen>) => s.set({ screen: { ...q, ...p } });
  const market = o.markets.find((m) => m.name === q.market) ?? o.markets[0], us = q.market === "US", bursa = q.market === "Bursa Malaysia";
  const fields = o.fields.filter((f) => us || f.group !== "Company"), named = useMemo(() => new Map(o.fields.map((f) => [f.name, f])), [o]);
  const scale = (r: ScreenRule) => (named.get(r.field)?.unit === "bn" ? 1e9 : 1);
  const body = { ...q, sector: q.sector || null, rules: q.rules.filter((r) => r.value !== null).map((r) => ({ ...r, value: r.value! * scale(r) })), sort: us ? "market_value" : "change_1y" };
  const [key, setKey] = useState(JSON.stringify(body)), now = JSON.stringify(body);
  useEffect(() => { const t = setTimeout(() => setKey(now), 300); return () => clearTimeout(t); }, [now]); // wait for typing to stop
  const { data, error } = usePolled<{ total: number; rows: ScreenRow[] }>((sig) => api("screen", "POST", JSON.parse(key), sig), key);
  const [held, setHeld] = useState(data);
  if (data && data !== held) setHeld(data);
  const found = data ?? (error ? undefined : held);
  const columns = [...new Set([...q.rules.map((r) => r.field), ...(us ? ALWAYS.US : ALWAYS.other)])].map((n) => named.get(n)!).filter(Boolean);
  const table: Column<ScreenRow>[] = [
    { key: "symbol", title: "Share", sort: (r) => r.symbol, cell: (r) => <button type="button" className="link two" onClick={() => s.set({ symbol: r.symbol, view: us || bursa || q.market === "Hong Kong" || q.market === "Singapore" ? "company" : "chart" })}>{r.symbol}<small>{r.name}</small></button> },
    ...columns.map((f): Column<ScreenRow> => ({ key: f.name, title: f.label, num: true, sort: (r) => (r[f.name] as number) ?? -Infinity, cell: (r) => <span className={f.name.startsWith("change") || f.name.endsWith("growth") || f.name === "above_200_day" ? tone(r[f.name] as number) : ""}>{text(f, r[f.name] as number | null)}</span> })),
    { key: "add", title: "", cell: (r) => { const on = s.watch?.some((w) => w.symbol === r.symbol); return <Button kind="ghost" small icon={on ? "check" : "plus"} aria-label={`${r.symbol} on your watchlist`} title={on ? "On your watchlist" : "Add to watchlist"} disabled={on} onClick={() => attempt(() => s.addWatch({ symbol: r.symbol, name: r.name }))} />; } }];
  const edit = (i: number, p: Partial<ScreenRule>) => set({ rules: q.rules.map((r, n) => (n === i ? { ...r, ...p } : r)) });
  return <div className="screener">
    <aside className="panel screen-rules" aria-label="Rules"><header><h2>Screener</h2></header>
      <div className="screen-form">
        <div className="starts" role="group" aria-label="Ready-made screens">{START.map(([name, about, p]) => <button key={name} type="button" title={about} aria-pressed={q.market === p.market && JSON.stringify(q.rules) === JSON.stringify(p.rules)} onClick={() => set({ sector: "", shariah: false, ...p })}>{name}</button>)}</div>
        <div className="pair"><Select wide label="Market" value={market.name} onChange={(m) => set({ market: m, sector: "", shariah: false, rules: m === "US" ? q.rules : q.rules.filter((r) => named.get(r.field)?.group !== "Company") })} options={o.markets.map((m) => [m.name, m.name])} />
          {market.sectors.length > 0 && <Select wide label="Sector" value={q.sector} onChange={(sector) => set({ sector })} options={[["", "All sectors"], ...market.sectors.map((x): [string, string] => [x, x])]} />}</div>
        {bursa && <div className="row between"><span>Shariah-compliant only</span><Switch label="Shariah-compliant only" on={q.shariah} onChange={(shariah) => set({ shariah })} /></div>}
        {(us || bursa) && <div className="row between"><span>Include rarely traded shares <Info about="rarely traded shares">Shares that trade little are hard to buy or sell near the price shown.</Info></span><Switch label="Include rarely traded shares" on={q.all_shares} onChange={(all_shares) => set({ all_shares })} /></div>}
        <h3>Rules <Info about="rules">A share has to pass every rule. One without the figure doesn't pass.</Info></h3>
        {q.rules.map((r, i) => { const f = named.get(r.field); return <div key={i} className="screen-rule"><Select wide label="Figure" value={r.field} onChange={(field) => edit(i, { field })} options={fields.map((x) => [x.name, x.label])} />{f?.about && <Info about={f.label}>{f.about}</Info>}
          <Select label="At least or at most" value={r.side} onChange={(side) => edit(i, { side: side as "min" })} options={[["min", "at least"], ["max", "at most"]]} /><NumberInput label="Value" unit={f?.unit === "bn" ? "billion" : f?.unit} value={r.value} onChange={(value) => edit(i, { value })} /><Button kind="ghost" small icon="trash" aria-label="Remove rule" onClick={() => set({ rules: q.rules.filter((_, n) => n !== i) })} /></div>; })}
        <Button small icon="plus" disabled={q.rules.length >= 15} onClick={() => set({ rules: [...q.rules, us ? rule("pe", "max", 20) : rule("change_1m", "min", 5)] })}>Add a rule</Button>
        {!us && <p className="muted">Rules on company accounts work for US shares only. For other markets, open a share to see its accounts.</p>}</div></aside>
    <section className="panel screen-results" aria-label="Results"><header><h2>{found ? `${found.total} ${found.total === 1 ? "share passes" : "shares pass"}` : "Results"}</h2><span className="muted">{found && found.total > found.rows.length ? `Showing the ${us ? "largest" : "first"} ${found.rows.length}. ` : ""}Prices from the close of {day(market.day)}</span></header>
      {error ? <p className="empty">{error}</p> : found ? <Table key={q.market} label="Shares that pass" rows={found.rows} id={(r) => r.symbol} columns={table} empty="Nothing passes every rule. Loosen one of them." /> : <div className="loading"><span className="spinner" /></div>}
      <p className="foot muted">A screen is a starting list, not advice. Open a share to see its accounts before deciding.</p></section></div>;
}

export default function Screener() {
  const { data, error, reload } = usePolled<ScreenOptions>(() => api("screen"), "screen");
  return <NeedsBrain what="Searching across the whole market">{data ? <Screening o={data} /> : error ? <div className="empty tall"><Icon name="warn" size={28} /><p>{error}</p><Button onClick={reload}>Try again</Button></div> : <div className="loading"><span className="spinner" /></div>}</NeedsBrain>;
}
