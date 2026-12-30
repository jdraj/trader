import { useState } from "react";
import { api } from "../api";
import { money, percent, qty, signedMoney, tone } from "../format";
import { INTERVALS, attempt, useApp } from "../store";
import type { Run, RunList, Strategy } from "../types";
import { Button, Confirm, Field, Info, Modal, Note, NumberInput, Segmented, Select, Table } from "../ui";
import { byHand } from "./Moomoo";

const SLOW = INTERVALS.filter(([k]) => k !== "1m" && k !== "5m"), currencyOf = (symbol: string) => (symbol.endsWith(".HK") ? "HKD" : symbol.endsWith(".KL") ? "MYR" : symbol.endsWith(".SI") ? "SGD" : "USD");

/** Starts a strategy, in simulation or on a Moomoo account. */
export function RunDialog({ strategy, onClose }: { strategy: Strategy; onClose: () => void }) {
  const s = useApp(), m = s.moomoo, [where, setWhere] = useState<"sim" | "moomoo">("sim"), [busy, setBusy] = useState(false);
  const [account, setAccount] = useState(String(s.accountId ?? "")), [interval, setInterval] = useState(s.interval);
  const [broker, setBroker] = useState<string>(), [budget, setBudget] = useState<number | null>(1000), [sure, setSure] = useState(false);
  const live = where === "moomoo", able = m?.accounts.filter((a) => a.shares) ?? [], chosen = able.find((a) => a.id === broker) ?? able[0], bars = live && !SLOW.some(([k]) => k === interval) ? "15m" : interval, currency = currencyOf(s.symbol);
  const blocked = live && chosen ? byHand(s.symbol, chosen.real) : null;
  const start = async () => {
    setBusy(true);
    const r = await attempt(() => (live ? api("moomoo/strategies", "POST", { strategy_id: strategy.id, account_id: chosen!.id, symbol: s.symbol, interval: bars, budget }) : api("automations", "POST", { strategy_id: strategy.id, account_id: +account, symbol: s.symbol, interval })), "Strategy started");
    setBusy(false);
    if (!r) return setSure(false);
    if (live) s.loadMoomoo().catch(() => {}); else { s.loadBusy().catch(() => {}); s.set({ accountId: +account }); }
    onClose();
  };
  const ready = live ? !!m?.connected && !!chosen && !!budget && !blocked : !!account;
  return <Modal title={`Run ${strategy.name} on ${s.symbol}`} onClose={onClose} actions={<><Button onClick={onClose}>Cancel</Button><Button kind="primary" busy={busy} disabled={!ready} onClick={() => (live && chosen!.real && !sure ? setSure(true) : start())}>{live && chosen?.real ? (sure ? "Yes, start with real money" : "Start with real money") : "Start"}</Button></>}>
    <Segmented label="Where to run" value={where} onChange={(v) => { setWhere(v); setSure(false); }} options={[["sim", "Simulation"], ["moomoo", "Moomoo"]]} />
    {!live ? <><p>It checks {s.symbol} each time a bar closes and trades by itself with pretend money. It only runs while Trader is open. Stop it any time under Accounts.</p>
      <Field label="Account"><Select wide label="Account" value={account} onChange={setAccount} options={s.accounts.map((a) => [String(a.id), `${a.name} (${a.currency})`])} /></Field></>
      : !m?.connected || !chosen ? <Note><div className="row wrap">{m?.on ? m.message ?? "This login has no accounts for shares." : "Connect Moomoo first."}<Button small onClick={() => { s.set({ view: "settings" }); onClose(); }}>Open Settings</Button></div></Note>
        : <><p>When a bar closes with a signal, Trader writes an order and notifies you. Nothing is bought or sold until you approve it.</p>
          <Field label="Account"><Select wide label="Moomoo account" value={chosen.id} onChange={(v) => { setBroker(v); setSure(false); }} options={able.map((a) => [a.id, a.real ? `${a.label}, real money` : a.label])} /></Field>
          <Field label="Money it may use" info="The size you set in the strategy is taken from this amount, not from your whole account. It buys again only after it has sold."><NumberInput label="Money it may use" value={budget} min={1} unit={currency} onChange={setBudget} /></Field></>}
    <Field label="Bar size" hint={live ? "At least 15 minutes, so you have time to approve." : undefined}><Segmented small label="Bar size" value={bars} onChange={setInterval} options={live ? SLOW : INTERVALS} /></Field>
    {blocked && <Note>{blocked}</Note>}
    {live && chosen && !blocked && (!strategy.spec.stop ? <Note>This strategy has no stop loss. A falling price only leads to a sell order when its exit rule comes true.</Note>
      : <p className="muted">{chosen.real ? "After a buy fills, Trader places the stop loss at Moomoo, where it works without you." : "Moomoo's Paper Trading accounts don't take stop orders. Trader watches the price and writes a sell order for you to approve."}</p>)}
    {sure && <div role="alert"><Note kind="bad">Orders you approve for this strategy spend real money. Run it on a Paper Trading account first if you haven't.</Note></div>}
  </Modal>;
}

/** Today's result against the daily loss limit, for each kind of account in use. */
export function Today({ list }: { list: RunList }) {
  const { limit } = list.today, kinds = (["paper", "real"] as const).filter((k) => list.today[k].hit || list.runs.some((r) => r.env === k && (r.active || r.held)));
  if (!kinds.length) return null;
  return <section className="panel pad loss-limit" aria-label="Strategies today">{kinds.map((k) => {
    const d = list.today[k], lost = Math.max(0, -(d.result ?? 0)), share = Math.min(100, (100 * lost) / limit);
    return <div key={k}><div className="row between"><b>Strategies today, {k === "real" ? "real money" : "Paper Trading"}</b><span className={tone(d.result)}>{d.result === null ? "Not available" : signedMoney(d.result, "MYR")}</span></div>
      <div className="meter" role="meter" aria-label="Share of the daily loss limit used" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(share)}><i className={d.hit || share >= 75 ? "high" : ""} style={{ width: `${d.hit ? 100 : share}%` }} /></div>
      <small className="muted">{d.hit ? `The limit of ${money(limit, "MYR", 0)} was reached. No more buys until 8 am Malaysian time.` : `${percent(share, 0)} of the ${money(limit, "MYR", 0)} daily loss limit used.`}</small></div>;
  })}</section>;
}

export function Runs({ rows, reload }: { rows: Run[]; reload: () => void }) {
  const s = useApp(), [ask, setAsk] = useState<Run | null>(null);
  const stop = (r: Run) => attempt(async () => { await api(`moomoo/strategies/${r.id}`, "DELETE"); reload(); s.loadMoomoo().catch(() => {}); }, "Strategy stopped");
  return <><Table label="Strategies on Moomoo" rows={rows} id={(r) => r.id} empty="Open a strategy, choose Run it, then Moomoo. It writes orders for you to approve." columns={[
    { key: "name", title: "Strategy", cell: (r) => r.name, sort: (r) => r.name }, { key: "symbol", title: "Symbol", cell: (r) => <><button type="button" className="link" onClick={() => s.set({ symbol: r.symbol, view: "chart" })}>{r.symbol}</button> <small className="muted">{INTERVALS.find(([k]) => k === r.interval)?.[1]}</small></> },
    { key: "account", title: "Account", cell: (r) => <span className={`money ${r.env === "real" ? "real" : ""}`}>{r.env === "real" ? "Real money" : "Paper Trading"}</span> },
    { key: "budget", title: "May use", num: true, cell: (r) => money(r.budget, r.currency, 0) }, { key: "held", title: "Holds", num: true, cell: (r) => (r.held ? qty(r.held) : "") },
    { key: "result", title: "Result", num: true, sort: (r) => r.result ?? 0, cell: (r) => (r.result === null ? "" : <span className={tone(r.result)}>{signedMoney(r.result, r.currency)}</span>) },
    { key: "prices", title: "Signals from", cell: (r) => <span className="muted">{r.prices ?? ""}</span> },
    { key: "message", title: "Latest", cell: (r) => r.message },
    { key: "act", title: "", cell: (r) => <span className="row">{r.waiting && <Button small kind="primary" onClick={() => s.set({ reviewing: r.waiting!.id })}>Review</Button>}{r.active ? <Button small onClick={() => (r.held ? setAsk(r) : stop(r))}>Stop</Button> : !r.waiting && <span className="chip">Stopped</span>}</span> }]} />
    <p className="foot muted">Results are before fees. <Info about="these strategies">Each strategy keeps count of the shares it bought and only sells those. Signals are checked when a bar closes, while Trader is running. They use Moomoo's prices when your account includes them for programs, and Yahoo's otherwise.</Info></p>
    {ask && <Confirm title={`Stop ${ask.name}?`} text={`It holds ${qty(ask.held)} ${ask.symbol}. They stay in your account${ask.env === "real" ? ", with the stop loss that's at Moomoo" : ". Trader keeps watching their stop loss, if there is one"}, but its exit rule and take profit no longer work.`} action="Stop strategy" onClose={() => setAsk(null)} onYes={() => stop(ask)} />}</>;
}

/** For real money only. Shows while real orders are allowed or something real is still under way. */
export function StopEverything() {
  const s = useApp(), b = s.busy, [ask, setAsk] = useState(false);
  if (!b?.real) return null;
  const go = () => attempt(async () => {
    const r = await api<{ strategies: number; withdrawn: number; cancelled: number; problems: string[] }>("stop-everything", "POST");
    s.loadMoomoo().catch(() => {}); s.loadAccounts().catch(() => {});
    if (r.problems.length) throw new Error(`Real-money strategies are stopped, but check the Moomoo app: ${r.problems.join(" ")}`);
    s.toast(r.strategies + r.withdrawn + r.cancelled ? `Real-money trading is stopped: ${r.strategies} ${r.strategies === 1 ? "strategy" : "strategies"}, ${r.withdrawn + r.cancelled} ${r.withdrawn + r.cancelled === 1 ? "order" : "orders"}` : "No real-money strategies or orders were waiting");
  });
  return <><Button small kind="danger" icon="stop" onClick={() => setAsk(true)}>Stop everything</Button>
    {ask && <Confirm title="Stop everything with real money?" text="This stops every strategy on your real account, withdraws its orders waiting for your approval, and cancels buys that haven't filled yet, also those you placed in the Moomoo app. What you hold and its stop losses stay. Simulation and Paper Trading keep running." action="Stop everything" onClose={() => setAsk(false)} onYes={go} />}</>;
}
