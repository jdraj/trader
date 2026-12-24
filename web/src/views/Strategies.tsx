import { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { palette } from "../charts/theme";
import { MonthHeatmap, TimeChart, TradeHistogram } from "../charts/viz";
import { chartDate, compact, money, percent, price, qty, signedMoney, signedPercent, tone } from "../format";
import { INTERVALS, attempt, useApp } from "../store";
import type { Backtest, CatalogItem, Condition, Group, Metrics, Operand, Spec, Strategy, Trade } from "../types";
import { Button, Confirm, Field, Icon, Info, Modal, Note, NumberInput, Segmented, Select, Table, Tabs, TextInput } from "../ui";
import { CodeEditor } from "./CodeEditor";

const CODE = `def signals(df, ta):
    """df has open, high, low, close and volume, one row per bar.
    Return two columns of True/False: when to enter, and when to exit.
    Trades happen at the open of the next bar."""
    fast = ta.ema(df, 20)
    slow = ta.ema(df, 50)
    entry = ta.crosses_above(fast, slow)
    exit = ta.crosses_below(fast, slow)
    return entry, exit
`;
const ind = (name: string, params: Record<string, number | string>): Operand => ({ kind: "indicator", name, params, output: "value", bars_ago: 0 });
const starter = (kind: "rules" | "python"): Spec => ({
  kind, direction: "long", code: kind === "python" ? CODE : "",
  entry: { match: "all", conditions: kind === "rules" ? [{ left: ind("ema", { length: 20, source: "close" }), op: "crosses_above", right: ind("ema", { length: 50, source: "close" }) }] : [] },
  exit: { match: "all", conditions: kind === "rules" ? [{ left: ind("ema", { length: 20, source: "close" }), op: "crosses_below", right: ind("ema", { length: 50, source: "close" }) }] : [] },
  stop: { type: "atr", value: 3 }, target: null, sizing: { type: "equity_percent", value: 100 },
});
const PRICES = ["open", "high", "low", "close", "volume"], cap = (s: string) => s[0].toUpperCase() + s.slice(1);

function OperandInput({ value, onChange, catalog, label }: { value: Operand; onChange: (o: Operand) => void; catalog: CatalogItem[]; label: string }) {
  const figures = useApp((s) => s.figures);
  const pick = value.kind === "number" ? "number" : value.kind === "price" ? `price:${value.field}` : value.kind === "company" ? `company:${value.name}` : `ind:${value.name}:${value.output}`;
  const options: [string, string][] = [["number", "A number"], ...PRICES.map((p): [string, string] => [`price:${p}`, cap(p) + (p === "volume" ? "" : " price")]),
    ...catalog.flatMap((c) => c.outputs.map((o): [string, string] => [`ind:${c.name}:${o}`, c.outputs.length > 1 ? `${c.label}, ${o}` : c.label])), ...figures.map((f): [string, string] => [`company:${f.name}`, `${f.label}, US companies`])];
  const change = (v: string) => {
    const [kind, name, output] = v.split(":");
    if (kind === "number") onChange({ kind: "number", value: 50 });
    else if (kind === "price") onChange({ kind: "price", field: name, bars_ago: 0 });
    else if (kind === "company") onChange({ kind: "company", name, bars_ago: 0 });
    else onChange({ kind: "indicator", name, output, params: value.name === name ? value.params : { ...catalog.find((c) => c.name === name)!.params }, bars_ago: 0 });
  };
  return <div className="operand"><Select wide label={label} value={pick} onChange={change} options={options} />
    {value.kind === "number" && <NumberInput label="Number" value={value.value ?? null} onChange={(v) => onChange({ ...value, value: v })} />}
    {value.kind === "indicator" && Object.entries(value.params ?? {}).filter(([k]) => k !== "source").map(([k, v]) => <NumberInput key={k} className="tiny" label={k} unit={k === "length" ? "bars" : k} value={v as number} min={0.1} max={1000} onChange={(x) => onChange({ ...value, params: { ...value.params, [k]: x ?? 0 } })} />)}</div>;
}
function Rules({ title, info, group, onChange, catalog }: { title: string; info: string; group: Group; onChange: (g: Group) => void; catalog: CatalogItem[] }) {
  const set = (i: number, c: Partial<Condition>) => onChange({ ...group, conditions: group.conditions.map((x, n) => (n === i ? { ...x, ...c } : x)) });
  return <section className="rules"><header><h3>{title} <Info about={title}>{info}</Info></h3>{group.conditions.length > 1 && <Segmented small label="How rules combine" value={group.match} onChange={(match) => onChange({ ...group, match })} options={[["all", "All must be true"], ["any", "Any one is enough"]]} />}</header>
    {group.conditions.map((c, i) => <div className="rule" key={i}><OperandInput label="Compare" value={c.left} catalog={catalog} onChange={(left) => set(i, { left })} />
      <Select label="Comparison" value={c.op} onChange={(op) => set(i, { op })} options={[["above", "is above"], ["below", "is below"], ["crosses_above", "crosses above"], ["crosses_below", "crosses below"]]} />
      <OperandInput label="With" value={c.right} catalog={catalog} onChange={(right) => set(i, { right })} /><Button kind="ghost" small icon="trash" aria-label="Remove rule" onClick={() => onChange({ ...group, conditions: group.conditions.filter((_, n) => n !== i) })} /></div>)}
    <Button small icon="plus" onClick={() => onChange({ ...group, conditions: [...group.conditions, { left: ind("rsi", { length: 14, source: "close" }), op: "below", right: { kind: "number", value: 30 } }] })}>Add a rule</Button></section>;
}
function Risk({ spec, set }: { spec: Spec; set: (p: Partial<Spec>) => void }) {
  return <section className="risk"><Field label="Direction"><Segmented small label="Direction" value={spec.direction} onChange={(direction) => set({ direction })} options={[["long", "Buy first"], ["short", "Sell short"]]} /></Field>
    <Field label="Stop loss" info="Closes a losing position. ATR measures how much price normally moves per bar, so ATR stops widen in wild markets."><div className="combo"><Select label="Stop loss type" value={spec.stop?.type ?? "none"} onChange={(t) => set(t === "none" ? { stop: null, ...(spec.target?.type === "risk_multiple" && { target: null }), ...(spec.sizing.type === "risk_percent" && { sizing: { type: "equity_percent", value: 100 } }) } : { stop: { type: t, value: t === "atr" ? 3 : 5 } })} options={[["none", "None"], ["percent", "Percent"], ["atr", "× ATR"]]} />{spec.stop && <NumberInput className="tiny" label="Stop loss size" value={spec.stop.value} min={0.01} max={100} onChange={(v) => set({ stop: { ...spec.stop!, value: v ?? 0 } })} />}</div></Field>
    <Field label="Take profit"><div className="combo"><Select label="Take profit type" value={spec.target?.type ?? "none"} onChange={(t) => set({ target: t === "none" ? null : { type: t, value: t === "percent" ? 10 : t === "atr" ? 5 : 2 } })} options={[["none", "None"], ["percent", "Percent"], ["atr", "× ATR"], ...(spec.stop ? [["risk_multiple", "× stop distance"] as [string, string]] : [])]} />{spec.target && <NumberInput className="tiny" label="Take profit size" value={spec.target.value} min={0.01} max={1000} onChange={(v) => set({ target: { ...spec.target!, value: v ?? 0 } })} />}</div></Field>
    <Field label="Position size" info="Invest a share of the account, or size each trade so that hitting the stop loses a fixed share of it. Never more than the account holds."><div className="combo"><Select label="Position size type" value={spec.sizing.type} onChange={(type) => set({ sizing: { type, value: type === "risk_percent" ? 1 : 100 } })} options={[["equity_percent", "% of account"], ...(spec.stop ? [["risk_percent", "% at risk"] as [string, string]] : [])]} /><NumberInput className="tiny" label="Position size" value={spec.sizing.value} min={0.01} max={100} onChange={(v) => set({ sizing: { ...spec.sizing, value: v ?? 0 } })} /></div></Field></section>;
}

const Stat = ({ label, value, sub, className = "", info }: { label: string; value: string; sub?: string; className?: string; info?: string }) => <div className="stat"><span>{label}{info && <Info about={label}>{info}</Info>}</span><b className={className}>{value}</b>{sub && <small>{sub}</small>}</div>;
function Results({ r, name, theme }: { r: Backtest; name: string; theme: string }) {
  const s = useApp(), m = r.summary, cur = r.instrument.currency, intraday = !["1d", "1wk"].includes(r.interval);
  const colors = useMemo(() => palette(false), [theme]);
  const lines = useMemo(() => [{ name: "This strategy", color: colors.series[0], points: r.equity }, { name: "Buy and hold", color: colors.series[1], points: r.buy_hold }], [r, colors]);
  const drops = useMemo(() => [{ name: "Below its peak", color: colors.series[0], points: r.drawdown, area: true }], [r, colors]);
  const beat = m.total_return - m.buy_hold_return, u = r.parts.unseen, t = r.parts.tuning;
  const csv = () => {
    const head = ["entry", "exit", "direction", "qty", "entry_price", "exit_price", "fees", "pnl", "return_percent", "reason"], iso = (x: number) => new Date(x * 1000).toISOString().slice(0, 16).replace("T", " ");
    const text = [head, ...r.trades.map((x) => [iso(x.entry_time), iso(x.exit_time), x.direction, x.qty, x.entry_price, x.exit_price, x.fees, x.pnl, x.return_percent, x.reason])].map((x) => x.join(",")).join("\n");
    const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([text], { type: "text/csv" })); a.download = `trades-${r.symbol.replace(/\W/g, "-")}.csv`; a.click(); URL.revokeObjectURL(a.href);
  };
  const compare: [string, (x: Metrics) => string][] = [["Return", (x) => signedPercent(x.total_return, 1)], ["Buy and hold", (x) => signedPercent(x.buy_hold_return, 1)], ["Worst drop", (x) => percent(-x.max_drawdown, 1)], ["Trades", (x) => String(x.trades)], ["Win rate", (x) => percent(x.win_rate, 0)], ["Profit factor", (x) => x.profit_factor?.toFixed(2) ?? "n/a"]];
  return <div className="report">
    <header className="report-head"><div><h2>{signedPercent(m.total_return, 1)} on {r.symbol}</h2><p>{beat >= 0 ? "Beat" : "Trailed"} buying and holding by {Math.abs(beat).toFixed(1)} points, {chartDate(r.start_time)} to {chartDate(r.end_time)}, after {money(m.fees, cur, 0)} in fees.</p></div>
      <Button small icon="chart" onClick={() => s.set({ shownTrades: { symbol: r.symbol, interval: r.interval, name, trades: r.trades }, symbol: r.symbol, interval: r.interval, view: "chart" })} disabled={!r.trades.length}>Show trades on chart</Button></header>
    {r.instrument.source === "Demo" && <Note>These prices are made up. The result says nothing about a real market.</Note>}
    {r.warnings.map((w) => <Note key={w}>{w}</Note>)}
    <div className="stats"><Stat label="Yearly return" value={signedPercent(m.annual_return, 1)} className={tone(m.annual_return)} sub={m.annual_return === null ? "Needs a year of data" : undefined} />
      <Stat label="Worst drop" value={percent(-m.max_drawdown, 1)} sub={`Holding: ${percent(-(m.buy_hold_drawdown ?? 0), 1)}`} info="The largest fall from a high point to the next low." />
      <Stat label="Sharpe ratio" value={m.sharpe?.toFixed(2) ?? "n/a"} info="Return compared with how bumpy the ride was. Above 1 is good, but short tests can flatter it." />
      <Stat label="Trades won" value={percent(m.win_rate, 0)} sub={`${m.trades} trades`} /><Stat label="Profit factor" value={m.profit_factor?.toFixed(2) ?? "n/a"} info="Money won divided by money lost. Below 1 loses money." />
      <Stat label="Average trade" value={m.average_trade === null ? "n/a" : signedMoney(m.average_trade)} className={tone(m.average_trade)} sub={cur} /></div>
    <section><h3>Account value <Info about="the unseen period">The part after the dashed line was held back as unseen data. Tune your rules on the earlier part and trust the later part more.</Info></h3><TimeChart lines={lines} theme={theme} height={260} split={r.split_time} intraday={intraday} format={(v) => (Math.abs(v) >= 1e6 ? compact(v) : money(v, "", 0))} label="Account value compared with buy and hold" /></section>
    <section><h3>Drops from the peak</h3><TimeChart lines={drops} theme={theme} height={130} intraday={intraday} format={(v) => percent(v, 1)} label="Drop from peak over time" /></section>
    {t && u && <section><h3>Earlier period against unseen period</h3><div className="table-wrap"><table><thead><tr><th>Period</th>{compare.map(([k]) => <th key={k} className="num">{k}</th>)}</tr></thead><tbody>{([["Earlier", t], ["Unseen", u]] as const).map(([k, x]) => <tr key={k}><th scope="row">{k}</th>{compare.map(([n, f]) => <td key={n} className="num">{f(x)}</td>)}</tr>)}</tbody></table></div></section>}
    {r.monthly.length > 1 && <section><h3>Return by month</h3><MonthHeatmap months={r.monthly} /></section>}
    {!!r.trades.length && <><section><h3>Spread of trade results</h3><TradeHistogram trades={r.trades} /></section>
      <section><header className="row between"><h3>All trades</h3><Button small icon="download" onClick={csv}>Save as CSV</Button></header>
        <Table<Trade & { n: number }> label="All trades" rows={r.trades.map((x, n) => ({ ...x, n }))} id={(x) => x.n} empty="" start={["in", -1]} columns={[
          { key: "in", title: "Entered", cell: (x) => chartDate(x.entry_time, intraday), sort: (x) => x.entry_time }, { key: "out", title: "Exited", cell: (x) => chartDate(x.exit_time, intraday), sort: (x) => x.exit_time },
          { key: "qty", title: "Quantity", num: true, cell: (x) => qty(x.qty) }, { key: "ep", title: "Entry", num: true, cell: (x) => price(x.entry_price) }, { key: "xp", title: "Exit", num: true, cell: (x) => price(x.exit_price) },
          { key: "pnl", title: "Result", num: true, sort: (x) => x.pnl, cell: (x) => <span className={tone(x.pnl)}>{signedMoney(x.pnl)}</span> }, { key: "ret", title: "Return", num: true, sort: (x) => x.return_percent, cell: (x) => signedPercent(x.return_percent, 1) }, { key: "why", title: "Closed by", cell: (x) => cap(x.reason), sort: (x) => x.reason }]} /></section></>}
  </div>;
}

function RunDialog({ strategy, onClose }: { strategy: Strategy; onClose: () => void }) {
  const s = useApp(), [account, setAccount] = useState(String(s.accountId ?? "")), [interval, setInterval] = useState(s.interval), [busy, setBusy] = useState(false);
  return <Modal title={`Run ${strategy.name} in simulation`} onClose={onClose} actions={<><Button onClick={onClose}>Cancel</Button><Button kind="primary" busy={busy} disabled={!account} onClick={async () => { setBusy(true); const r = await attempt(() => api("automations", "POST", { strategy_id: strategy.id, account_id: +account, symbol: s.symbol, interval }), "Automation started"); setBusy(false); if (r) { s.set({ accountId: +account }); onClose(); } }}>Start automation</Button></>}>
    <p>It checks {s.symbol} each time a bar closes and trades by itself with pretend money. It only runs while Trader is open. Stop it any time under Accounts.</p>
    <Field label="Account"><Select wide label="Account" value={account} onChange={setAccount} options={s.accounts.map((a) => [String(a.id), `${a.name} (${a.currency})`])} /></Field><Field label="Bar size"><Segmented small label="Bar size" value={interval} onChange={setInterval} options={INTERVALS} /></Field></Modal>;
}

type Work = { id: number | null; name: string; spec: Spec; base: string };
const work = (x: Strategy): Work => ({ id: x.id, name: x.name, spec: x.spec, base: JSON.stringify([x.name, x.spec]) });
export default function Strategies() {
  const s = useApp(), [w, setW] = useState<Work | null>(null), [busy, setBusy] = useState(""), [tab, setTab] = useState<"rules" | "risk">("rules"), [run, setRun] = useState(false), [del, setDel] = useState(false);
  const [test, setTest] = useState<{ start: string; end: string; cash: number | null; holdout: number | null }>({ start: "", end: "", cash: 10000, holdout: 30 });
  const current = s.strategies.find((x) => x.id === w?.id), dirty = !!w && JSON.stringify([w.name, w.spec]) !== w.base;
  useEffect(() => { // open what the assistant just made, or the first strategy
    const want = s.strategies.find((x) => x.id === s.strategyId) ?? (w ? undefined : s.strategies[0]);
    if (want && (!w || (!dirty && (w.id !== want.id || JSON.stringify([want.name, want.spec]) !== w.base)))) { setW(work(want)); if (s.strategyId !== want.id) s.set({ strategyId: want.id }); }
  }, [s.strategies, s.strategyId]);
  const set = (p: Partial<Spec>) => w && setW({ ...w, spec: { ...w.spec, ...p } });
  const [leave, setLeave] = useState<(() => void) | null>(null);
  const guard = (go: () => void) => (dirty ? setLeave(() => go) : go());
  const create = (kind: "rules" | "python") => guard(() => { s.set({ strategyId: null }); setTab("rules"); setW({ id: null, name: kind === "rules" ? "New rules strategy" : "New Python strategy", spec: starter(kind), base: "" }); });
  const save = async () => { if (!w) return; const r = await api<Strategy>(w.id ? `strategies/${w.id}` : "strategies", w.id ? "PUT" : "POST", { name: w.name, spec: w.spec }); setW(work(r)); await s.loadStrategies(); s.set({ strategyId: r.id }); return r; };
  const backtest = async () => {
    setBusy("test");
    await attempt(async () => { const id = dirty || !w!.id ? (await save())!.id : w!.id!; const r = await api<Backtest>("backtest", "POST", { strategy_id: id, symbol: s.symbol, interval: s.interval, start: test.start || null, end: test.end || null, cash: test.cash, holdout_percent: test.holdout ?? 0 }); s.set({ backtests: { ...useApp.getState().backtests, [id]: r } }); });
    setBusy("");
  };
  const result = w?.id ? s.backtests[w.id] : undefined, review = !!current?.needs_approval;
  return (
    <div className="strategies">
      <aside className="panel strategy-list" aria-label="Your strategies"><header><h2>Strategies</h2></header><div className="row pad-x"><Button small icon="plus" onClick={() => create("rules")}>Rules</Button><Button small icon="plus" onClick={() => create("python")}>Python</Button></div>
        <ul>{s.strategies.map((x) => <li key={x.id}><button type="button" aria-current={x.id === w?.id || undefined} onClick={() => guard(() => { setW(work(x)); s.set({ strategyId: x.id }); })}><b>{x.name}</b><small>{x.spec.kind === "rules" ? "Rules" : "Python"}{x.author === "ai" ? ", by the assistant" : ""}{x.needs_approval ? ", needs review" : ""}</small></button></li>)}</ul>
        {!s.strategies.length && <p className="empty">Start with rules or Python, or describe an idea to the assistant.</p>}</aside>
      {!w ? <div className="panel empty tall"><h3>Build your first strategy</h3><p>Choose conditions from menus, write Python, or ask the assistant on the Chart screen to turn an idea into rules.</p><Button kind="primary" onClick={() => create("rules")}>Start with rules</Button></div> : <>
        <section className="panel editor" aria-label="Strategy editor"><header className="editor-head"><TextInput label="Strategy name" value={w.name} maxLength={100} onChange={(name) => setW({ ...w, name })} />
          <Button small kind={dirty || review ? "primary" : "soft"} busy={busy === "save"} disabled={!dirty && !review} onClick={async () => { setBusy("save"); await attempt(save, review ? "Approved and saved" : "Strategy saved"); setBusy(""); }}>{review ? "Approve and save" : dirty ? "Save" : "Saved"}</Button>
          {w.id && <Button small kind="ghost" icon="trash" aria-label="Delete strategy" onClick={() => setDel(true)} />}</header>
          {review && <Note>The assistant wrote this code. Read it before you approve it, because it runs on your computer.</Note>}
          <Tabs label="Strategy parts" value={tab} onChange={setTab} options={[["rules", w.spec.kind === "rules" ? "Entry and exit" : "Code"], ["risk", "Risk and size"]]} />
          <div className="editor-body">{tab === "risk" ? <Risk spec={w.spec} set={set} /> : w.spec.kind === "python" ? <CodeEditor value={w.spec.code} onChange={(code) => set({ code })} /> : <>
            <Rules title={w.spec.direction === "long" ? "Buy when" : "Sell short when"} info="Checked when each bar closes. The trade happens at the next bar's open." group={w.spec.entry} onChange={(entry) => set({ entry })} catalog={s.catalog} />
            <Rules title="Close the position when" info="Works alongside the stop loss and take profit. Whichever comes first wins." group={w.spec.exit} onChange={(exit) => set({ exit })} catalog={s.catalog} /></>}</div>
          <footer className="test-bar"><div className="row wrap"><button type="button" className="symbol-button" onClick={() => s.set({ searchOpen: "open" })}><Icon name="search" size={16} /><b>{s.symbol}</b></button><Select label="Bar size" value={s.interval} onChange={(interval) => s.set({ interval })} options={INTERVALS} /></div>
            <details className="fold"><summary>Test settings<span>{test.start || test.end ? `${test.start || "start"} to ${test.end || "now"}` : "All available history"}</span></summary><div className="grid-2">
              <Field label="From"><span className="input"><input type="date" aria-label="From date" value={test.start} onChange={(e) => setTest({ ...test, start: e.target.value })} /></span></Field><Field label="To"><span className="input"><input type="date" aria-label="To date" value={test.end} onChange={(e) => setTest({ ...test, end: e.target.value })} /></span></Field>
              <Field label="Starting cash"><NumberInput label="Starting cash" min={1} value={test.cash} onChange={(cash) => setTest({ ...test, cash })} /></Field><Field label="Unseen part" info="The most recent share of the data, reported separately so you can spot rules that only fit the past."><NumberInput label="Unseen part" unit="%" min={0} max={80} value={test.holdout} onChange={(holdout) => setTest({ ...test, holdout })} /></Field></div></details>
            <div className="row"><Button kind="primary" icon="play" busy={busy === "test"} disabled={review && !dirty} onClick={backtest}>Run backtest</Button><Button disabled={!w.id || dirty || review} title={dirty ? "Save first" : undefined} onClick={() => setRun(true)}>Run in simulation</Button></div></footer></section>
        <section className="panel report-pane" aria-label="Backtest results" aria-busy={busy === "test"}>{result ? <Results r={result} name={w.name} theme={s.theme + s.safeColors} /> : <div className="empty tall"><h3>No test yet</h3><p>Run a backtest to see how these rules would have done on {s.symbol}, next to simply buying and holding.</p></div>}</section></>}
      {run && current && <RunDialog strategy={current} onClose={() => setRun(false)} />}
      {del && w?.id && <Confirm title={`Delete ${w.name}?`} text="Automations already running a copy of it keep going." action="Delete strategy" onClose={() => setDel(false)} onYes={() => attempt(async () => { await api(`strategies/${w.id}`, "DELETE"); setW(null); s.set({ strategyId: null }); await s.loadStrategies(); }, "Strategy deleted")} />}
      {leave && <Confirm title="Discard unsaved changes?" text={`${w?.name} has changes that aren't saved.`} action="Discard changes" onClose={() => setLeave(null)} onYes={leave} />}
    </div>
  );
}
