import { useMemo, useState } from "react";
import { api, usePolled } from "../api";
import { Card, GroupBars, RangeBar } from "../charts/research";
import { palette } from "../charts/theme";
import { TimeChart } from "../charts/viz";
import { compact, day as nice, percent, price, signedPercent, tone } from "../format";
import { useTick } from "../live";
import { ask } from "../panels/Assistant";
import { attempt, useApp } from "../store";
import type { Company as Data } from "../types";
import { Button, Icon, Info, Note, Segmented, Table } from "../ui";

const stamp = (day: string) => Date.parse(`${day}T00:00:00Z`) / 1000;
const month = (day: string) => new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { timeZone: "UTC", month: "short", year: "2-digit" });
const EXAMPLES = [["AAPL", "Apple"], ["NVDA", "NVIDIA"], ["JPM", "JPMorgan"], ["1155.KL", "Maybank"], ["0700.HK", "Tencent"]];
const show = (name: string, unit: string, v: number | null | undefined) => (v == null ? "n/a" : name === "market_value" ? compact(v) : unit === "%" ? percent(v, 1) : v.toFixed(Math.abs(v) >= 100 ? 0 : v < 10 ? 2 : 1));

function Page({ c }: { c: Data }) {
  const s = useApp(), theme = s.theme + s.safeColors, colors = useMemo(() => palette(false), [theme]), [by, setBy] = useState<"years" | "quarters">("years");
  const rows = c[by], bank = /^Financ/.test(c.sector ?? ""), label = (end: string) => (by === "years" ? String(new Date(end).getUTCFullYear()) : month(end));
  const old = (Date.now() - Date.parse(c.to)) / 86400000 > (c.source === "sec" ? 200 : 500);
  const margins = useMemo(() => ([["net", "Profit margin"], ["operating", "Operating margin"]] as const).map(([k, name], i) => ({ name, color: colors.series[i], points: c.margins.filter((m) => m[k] != null).map((m) => ({ time: stamp(m.end), value: m[k]! })) })).filter((l) => l.points.length > 1), [c, colors]);
  const value = useMemo(() => c.value.filter((v) => v.pe <= 150), [c]), middle = useMemo(() => [...c.value].map((v) => v.pe).sort((a, b) => a - b)[Math.floor(c.value.length / 2)], [c]);
  const valueLines = useMemo(() => [{ name: "Price to earnings", color: colors.series[0], points: value.map((v) => ({ time: stamp(v.day), value: v.pe })) }, { name: "Its own middle", color: colors.text, dashed: true, points: value.length ? [value[0], value.at(-1)!].map((v) => ({ time: stamp(v.day), value: middle })) : [] }], [value, middle, colors]);
  const tick = useTick(c.symbol);
  const watched = s.watch?.some((w) => w.symbol === c.symbol), pe = c.ratios.pe;
  return <>
    <header className="company-head"><div><h1>{c.name}</h1><p className="muted">{[c.symbol, c.sector, c.industry].filter(Boolean).join(", ")}</p></div>
      {(tick ?? c).price != null && <strong>{price((tick ?? c).price)}</strong>}{tick && <b className={tone(tick.change_percent)}>{signedPercent(tick.change_percent)}</b>}{c.shariah && <span className="chip filled">Shariah-compliant</span>}
      <span className="grow" />
      {c.next_report && <div className="next-report"><small>Next results</small><b>{nice(c.next_report.day)}{c.next_report.estimate ? ", estimated" : ""}</b></div>}
      <Button small icon="bell" onClick={() => s.set({ alerting: { symbol: c.symbol } })}>Alert</Button>
      <Button small icon="chart" onClick={() => s.set({ view: "chart", interval: "1d" })}>Chart</Button>
      {!watched && <Button small icon="plus" onClick={() => attempt(() => s.addWatch({ symbol: c.symbol, name: c.name }))}>Watch</Button>}
      <Button small icon="spark" onClick={() => { if (s.ai.some((a) => a.stored_in)) s.set({ view: "chart", interval: "1d", side: "assistant", sideOpen: true }); ask(`Look at the accounts of ${c.name} (${c.symbol}). In plain words: is the business growing and profitable, is its debt a worry, and is the share price high or low against its sector and its own past? What would you check next?`); }}>Ask the assistant</Button></header>
    {old && <Note>The newest figures found are from {nice(c.to)}. The company has probably published since, so check its latest report.</Note>}
    <section className="ratios">{s.figures.map((f) => { const v = c.ratios[f.name], range = c.sector_range[f.name]; return <div key={f.name} className="panel"><span>{f.label} <Info about={f.label}>{f.about}{range && ` The bar runs from the low to the high of its sector, leaving out the extremes. The line marks the middle.`}</Info></span><b>{show(f.name, f.unit, v)}</b>
      {v != null && range ? <><RangeBar value={v} range={range} /><small>Sector middle {show(f.name, f.unit, range[1])}</small></> : null}</div>; })}</section>
    <div className="cards">
      <Card title="Revenue and profit" end={<Segmented small label="Period" value={by} onChange={setBy} options={[["years", "Yearly"], ["quarters", "Quarterly"]]} />}>
        {rows.length ? <GroupBars label="Revenue, profit and free cash" groups={rows.map((r) => ({ label: label(r.end), values: bank ? [r.revenue, r.net_income] : [r.revenue, r.net_income, r.free_cash] }))} bars={[{ name: "Revenue", color: colors.series[0] }, { name: "Profit", color: colors.series[1] }, { name: "Free cash", color: colors.series[2] }].slice(0, bank ? 2 : 3)} /> : <p className="empty">No figures by quarter.</p>}
        <p className="muted">In {c.currency}.{!bank && " Free cash is what is left after running costs and investment."}</p></Card>
      <Card title="Cash and debt" info={<Info about="cash and debt">Debt due after more than a year, and cash that can be used right away.</Info>}>
        {c.balance.some((b) => b.cash != null || b.long_term_debt != null) ? <GroupBars label="Cash and long-term debt" groups={c.balance.slice(-12).map((b) => ({ label: month(b.end), values: [b.cash, b.long_term_debt] }))} bars={[{ name: "Cash", color: colors.series[2] }, { name: "Long-term debt", color: colors.series[1] }]} /> : <p className="empty">This company doesn't report these in a form Trader can read. That is common for banks.</p>}
        <p className="muted">In {c.currency}, at the end of each reported period.</p></Card>
      {value.length > 20 && <Card title="Valuation over time" info={<Info about="this chart">The price against a year of profit, using only what had been published on each day. Above the dashed line the share costs more than it usually has.</Info>}>
        <TimeChart lines={valueLines} theme={theme} height={210} format={(v) => v.toFixed(1)} label="Price to earnings over ten years" />
        <p className="muted">{pe == null ? "No figure now, because the company made a loss over the last year." : `Now ${pe.toFixed(1)}, against a middle of ${middle.toFixed(1)} since ${value[0].day.slice(0, 4)}.`}{value.length < c.value.length ? " Values above 150 aren't drawn." : ""}</p></Card>}
      {margins.length > 0 && <Card title="Margins" info={<Info about="margins">What is kept from each 100 of revenue, over the twelve months before each date.</Info>}><TimeChart lines={margins} theme={theme} height={210} format={(v) => percent(v, 1)} label="Margins" /></Card>}
      {c.peers.length > 1 && <Card className="full" title="Similar companies" info={<Info about="similar companies">The same industry first, then the same sector, closest in size.</Info>}><Table label="Similar companies" rows={c.peers} id={(p) => p.symbol} empty="" columns={[
        { key: "n", title: "Company", cell: (p) => <button type="button" className="link" onClick={() => s.set({ symbol: p.symbol })}>{p.symbol}<span className="muted"> {p.name}</span></button>, sort: (p) => p.symbol },
        { key: "mv", title: "Market value", num: true, cell: (p) => compact(p.market_value), sort: (p) => p.market_value }, { key: "pe", title: "P/E", num: true, cell: (p) => p.pe?.toFixed(1) ?? "n/a", sort: (p) => p.pe ?? Infinity },
        { key: "g", title: "Revenue growth", num: true, cell: (p) => <span className={tone(p.revenue_growth)}>{signedPercent(p.revenue_growth, 1)}</span>, sort: (p) => p.revenue_growth ?? -Infinity }, { key: "m", title: "Profit margin", num: true, cell: (p) => percent(p.net_margin, 1), sort: (p) => p.net_margin ?? -Infinity },
        { key: "r", title: "Return on equity", num: true, cell: (p) => percent(p.return_on_equity, 1), sort: (p) => p.return_on_equity ?? -Infinity }, { key: "d", title: "Debt to equity", num: true, cell: (p) => p.debt_to_equity?.toFixed(2) ?? "n/a", sort: (p) => p.debt_to_equity ?? Infinity },
        { key: "y", title: "1 year", num: true, cell: (p) => <span className={tone(p.change_1y)}>{signedPercent(p.change_1y, 1)}</span>, sort: (p) => p.change_1y ?? -Infinity }]} /></Card>}
      {c.about && <Card className="full" title="What it does"><p className="about">{c.about}</p></Card>}
    </div>
    <p className="muted">{c.source === "sec" ? <>From the company's own filings with the US regulator, up to {nice(c.to)}{c.reports[0] && `, last published ${nice(c.reports[0].day)}`}. You can use these figures in strategies and backtests.</>
      : <>From Yahoo Finance, up to {nice(c.to)}. Yahoo doesn't say when each figure was published, so these can't be used in backtests.</>}</p></>;
}

export default function Company() {
  const s = useApp(), { data, error, reload } = usePolled<Data>((sig) => api(`company?symbol=${encodeURIComponent(s.symbol)}`, "GET", undefined, sig), s.symbol);
  return <div className="page company">{data ? <Page c={data} /> : error ? <div className="panel empty tall"><Icon name="company" size={28} /><h3>No accounts for {s.symbol}</h3><p>{error}</p>
    <div className="row wrap">{EXAMPLES.map(([symbol, name]) => <Button key={symbol} small onClick={() => s.set({ symbol })}>{name}</Button>)}</div><div className="row"><Button onClick={() => s.set({ searchOpen: "open" })} icon="search">Find a company</Button><Button onClick={reload}>Try again</Button></div></div>
    : <div className="loading"><span className="spinner" /></div>}</div>;
}
