import { useMemo, useState } from "react";
import { api, usePolled } from "../api";
import { palette } from "../charts/theme";
import { Allocation, ResultBars, TimeChart } from "../charts/viz";
import { money, percent, signedMoney, signedPercent, tone, when } from "../format";
import { MoomooAccounts } from "../panels/Moomoo";
import { OpenOrders, openRows, Orders, Positions } from "../panels/Orders";
import { Plans, usePlans } from "../panels/Plans";
import { StopEverything } from "../panels/Runs";
import { attempt, useApp } from "../store";
import type { Account, Automation, Costs, Order, Point } from "../types";
import { Button, Confirm, Field, Info, Modal, NumberInput, Segmented, Select, Table, Tabs, TextInput } from "../ui";

const CURRENCIES = [["USD", "US dollar"], ["MYR", "Malaysian ringgit"], ["HKD", "Hong Kong dollar"], ["SGD", "Singapore dollar"], ["JPY", "Japanese yen"], ["AUD", "Australian dollar"], ["CNY", "Chinese yuan"], ["GBP", "British pound"], ["EUR", "Euro"]] as const;
export const COST_FIELDS: [keyof Costs, string, string, string][] = [
  ["per_order", "Fee per order", "", "A flat charge on every order."], ["percent", "Commission", "%", "Percent of the order value."],
  ["per_unit", "Fee per share", "", "Charged for each share, such as US settlement fees."], ["slippage_bps", "Slippage", "bps", "How much worse than the quoted price you usually fill. 5 bps is 0.05%."]];

function NewAccount({ onClose }: { onClose: () => void }) {
  const s = useApp(), [name, setName] = useState(""), [currency, setCurrency] = useState("USD"), [cash, setCash] = useState<number | null>(10000), [costs, setCosts] = useState<Costs | null>(null), [busy, setBusy] = useState(false);
  const { data: presets } = usePolled<Record<string, Costs>>(() => api("costs"), "costs");
  const c = costs ?? presets?.[currency] ?? presets?.other;
  const save = async () => { setBusy(true); const a = await attempt(() => api<Account>("accounts", "POST", { name, currency, cash, costs: c }), "Account created"); setBusy(false); if (a) { await s.loadAccounts(); s.set({ accountId: a.id }); onClose(); } };
  return <Modal title="New simulation account" onClose={onClose} actions={<><Button onClick={onClose}>Cancel</Button><Button kind="primary" busy={busy} disabled={!name.trim() || !cash || cash <= 0} onClick={save}>Create account</Button></>}>
    <Field label="Name"><TextInput autoFocus label="Name" value={name} onChange={setName} maxLength={60} placeholder="Bursa swing trades" /></Field>
    <div className="grid-2"><Field label="Currency" info="An account trades symbols priced in its own currency: USD for US stocks and crypto, MYR for Bursa."><Select wide label="Currency" value={currency} onChange={(v) => { setCurrency(v); setCosts(null); }} options={CURRENCIES.map(([k, n]) => [k, `${k}, ${n}`])} /></Field>
      <Field label="Starting cash"><NumberInput label="Starting cash" value={cash} min={1} onChange={setCash} unit={currency} /></Field></div>
    <details className="fold"><summary>Trading costs<span>{c && `${c.per_order} + ${c.percent}%`}</span></summary>
      <p className="muted">Starting values are estimates of Moomoo Malaysia's fees from third-party reviews. Check them against your own fee schedule.</p>
      {c && <div className="grid-2">{COST_FIELDS.map(([k, label, unit, info]) => <Field key={k} label={label} info={info}><NumberInput label={label} value={c[k]} min={0} unit={unit || currency} onChange={(v) => setCosts({ ...c, [k]: v ?? 0 })} /></Field>)}</div>}</details>
  </Modal>;
}

export default function Accounts() {
  const s = useApp(), live = s.accountsTab === "moomoo";
  const tabs = <Segmented label="Kind of account" value={s.accountsTab} onChange={(accountsTab) => s.set({ accountsTab })} options={[["sim", "Simulation"], ["moomoo", s.moomoo?.waiting ? `Moomoo (${s.moomoo.waiting} waiting)` : "Moomoo"]]} />;
  return live ? <div className="page"><header className="page-head"><h1>Accounts</h1>{tabs}<span className="only-narrow"><StopEverything /></span></header><MoomooAccounts /></div> : <Simulation tabs={tabs} />;
}
function Simulation({ tabs }: { tabs: React.ReactNode }) {
  const s = useApp(), [making, setMaking] = useState(false), [ask, setAsk] = useState<"reset" | "delete" | null>(null), [tab, setTab] = useState<"positions" | "orders" | "history" | "automations" | "plans">("positions");
  const a = s.accounts.find((x) => x.id === s.accountId);
  const { data: orders = [] } = usePolled<Order[]>(() => (a ? api(`accounts/${a.id}/orders`) : Promise.resolve([])), `${a?.id}|orders`, 10000);
  const { data: history } = usePolled<Point[]>(() => (a ? api(`accounts/${a.id}/history`) : Promise.resolve([])), `${a?.id}|history`, 60000);
  const { data: autos = [], reload } = usePolled<Automation[]>(() => api("automations"), "automations", 10000);
  const { rows: plans, reload: plansAgain } = usePlans("sim", a && String(a.id));
  const mine = autos.filter((x) => x.account_id === a?.id), active = autos.filter((x) => x.active);
  const lines = useMemo(() => { const p = palette(false); const shift = -new Date().getTimezoneOffset() * 60; return history && a ? [{ name: "Account value", color: p.series[0], area: false, points: [...history.map((x) => ({ time: x.time + shift, value: x.value })), { time: Date.now() / 1000 + shift, value: a.equity }] }] : []; }, [history, a?.equity, s.theme]);
  const closed = orders.filter((o) => o.realized != null).sort((x, y) => x.filled_at! - y.filled_at!).slice(-40);
  const gain = a ? a.equity - a.starting_cash : 0;
  return (
    <div className="page"><header className="page-head"><h1>Accounts</h1>{tabs}<span className="grow" />
      {!!active.length && <Button kind="danger" icon="stop" onClick={() => attempt(async () => { await api("automations", "DELETE"); reload(); }, "All automations stopped")}>{active.length === 1 ? "Stop the automation" : `Stop all ${active.length} automations`}</Button>}
      <Button kind="primary" icon="plus" onClick={() => setMaking(true)}>New account</Button></header>
      <div className="account-picker" role="group" aria-label="Choose an account">{s.accounts.map((x) => <button key={x.id} type="button" aria-pressed={x.id === a?.id} onClick={() => s.set({ accountId: x.id })}><span>{x.name}</span><b>{money(x.equity, x.currency)}</b><small className={tone(x.equity - x.starting_cash)}>{signedPercent(100 * (x.equity / x.starting_cash - 1))}</small></button>)}</div>
      {!a ? <div className="empty tall"><h3>No accounts yet</h3><p>Create one with pretend money to practise trades and test strategies.</p></div> : <>
        <div className="account-top">
          <section className="panel pad"><div className="headline"><div><span className="muted">Account value</span><strong>{money(a.equity, a.currency)}</strong><span className={tone(gain)}>{signedMoney(gain, a.currency)} ({signedPercent((100 * gain) / a.starting_cash)}) since {when(a.created)}</span></div></div>
            {lines[0]?.points.length > 1 ? <TimeChart lines={lines} theme={s.theme} height={210} intraday format={(v) => money(v)} label="Account value over time" /> : <p className="empty">The value line starts once this account has a few price updates.</p>}</section>
          <section className="panel pad"><h2>Where the money is</h2><Allocation currency={a.currency} parts={[{ name: "Cash", value: Math.max(0, a.buying_power) }, ...a.positions.map((p) => ({ name: p.symbol, value: Math.abs(p.value) }))]} />
            <dl className="summary"><div><dt>Realised result</dt><dd className={tone(a.stats.realized)}>{signedMoney(a.stats.realized, a.currency)}</dd></div><div><dt>Closed trades won</dt><dd>{a.stats.closed ? `${a.stats.wins} of ${a.stats.closed} (${percent((100 * a.stats.wins) / a.stats.closed, 0)})` : "None yet"}</dd></div><div><dt>Fees paid</dt><dd>{money(a.stats.fees, a.currency)}</dd></div></dl></section>
          <section className="panel pad"><h2>Results by trade</h2>{closed.length ? <ResultBars currency={a.currency} items={closed.map((o) => ({ label: `${o.symbol}, ${when(o.filled_at!)}`, value: o.realized! }))} /> : <p className="empty">Close a position to see results here.</p>}</section>
        </div>
        <section className="panel"><Tabs label="Account details" value={tab} onChange={setTab} options={[["positions", "Positions", a.positions.length], ["orders", "Open orders", openRows(orders.filter((o) => o.status === "open")).length], ["history", "History"], ["automations", "Automations", mine.filter((x) => x.active).length], ["plans", "Step plans", plans.filter((p) => p.active).length]]}
          end={<><Button small onClick={() => setAsk("reset")}>Reset</Button><Button small onClick={() => setAsk("delete")}>Delete</Button></>} />
          {tab === "positions" && <Positions account={a} orders={orders} />}{tab === "orders" && <OpenOrders orders={orders.filter((o) => o.status === "open")} />}{tab === "history" && <Orders rows={orders.filter((o) => o.status !== "open")} />}
          {tab === "plans" && <Plans rows={plans} reload={plansAgain} />}
          {tab === "automations" && <Table label="Automations" rows={mine} id={(x) => x.id} empty="Open a strategy and choose Run to start one." columns={[
            { key: "name", title: "Strategy", cell: (x) => x.name }, { key: "symbol", title: "Symbol", cell: (x) => x.symbol }, { key: "interval", title: "Bars", cell: (x) => x.interval },
            { key: "message", title: "Latest", cell: (x) => x.message }, { key: "act", title: "", cell: (x) => x.active ? <Button small onClick={() => attempt(async () => { await api(`automations?id=${x.id}`, "DELETE"); reload(); }, "Automation stopped")}>Stop</Button> : <span className="chip">Stopped</span> }]} />}
          <p className="foot muted">Share fees: {a.costs.per_order} per order, {a.costs.percent}% commission, {a.costs.slippage_bps} bps slippage. Crypto and forex use their own estimates. <Info about="how orders fill">Orders fill against one-minute prices that arrive after you place them, and only while Trader is running. After a break, it catches up from recent prices.</Info></p></section></>}
      {making && <NewAccount onClose={() => setMaking(false)} />}
      {ask && a && <Confirm title={ask === "reset" ? `Reset ${a.name}?` : `Delete ${a.name}?`} action={ask === "reset" ? "Reset account" : "Delete account"} text={ask === "reset" ? `This removes its positions, orders and history, stops its automations, and sets cash back to ${money(a.starting_cash, a.currency)}.` : "This permanently removes the account with its positions, orders and automations."} onClose={() => setAsk(null)}
        onYes={() => attempt(async () => { await (ask === "reset" ? api(`accounts/${a.id}/reset`, "POST") : api(`accounts/${a.id}`, "DELETE")); await s.loadAccounts(); reload(); }, ask === "reset" ? "Account reset" : "Account deleted")} />}
    </div>
  );
}
