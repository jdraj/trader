import { type ReactNode, useEffect, useState } from "react";
import { api, usePolled } from "../api";
import { Allocation } from "../charts/viz";
import { desktop, OpenDSetup } from "../desktop";
import { day, money, percent, price, qty, signedMoney, sourceName, tone, when } from "../format";
import { contracts, named, parseOption } from "../options";
import { attempt, useApp } from "../store";
import type { AccountLimits, Instrument, LiveTicket, MoomooAccount, MoomooDetail, MoomooPosition, MoomooStatus, OrderChecks, RunList } from "../types";
import { Button, Confirm, Field, Icon, Info, Modal, Note, NumberInput, Segmented, Switch, Table, Tabs, TextInput } from "../ui";
import { Plans, usePlans } from "./Plans";
import { Today, Runs } from "./Runs";
import type { Draft } from "./Ticket";

const Kind = ({ real }: { real: boolean }) => <span className={`money ${real ? "real" : ""}`}>{real ? "Real money" : "Paper Trading"}</span>;
const amount = (symbol: string, n: number) => (parseOption(symbol) ? `${contracts(n)} of ${named(symbol)}` : `${qty(n)} ${symbol}`);
export const line = (t: LiveTicket) => `${t.side === "buy" ? "Buy" : "Sell"} ${amount(t.symbol, t.qty)}`;
export const STATUS: Record<LiveTicket["status"], string> = { waiting: "Waiting for you", sending: "Sending", sent: "At Moomoo", filled: "Filled", cancelled: "Cancelled", failed: "Not accepted", unclear: "Unclear", dismissed: "Dismissed", expired: "Expired" };
export const STOP: Record<string, string> = { waiting: "goes in after the buy fills", sending: "being placed", placed: "in place at Moomoo", failed: "NOT in place", unclear: "unclear, check the Moomoo app", releasing: "being cancelled for a sale", released: "cancelled for a sale", filled: "sold these shares", gone: "NOT in place, cancelled at Moomoo" };

/** Moomoo takes no real orders for Malaysian shares from other programs. The server refuses them too, in `broker.by_hand`. */
export const byHand = (symbol: string, real: boolean) => (real && symbol.endsWith(".KL") ? `Moomoo doesn't take real orders for Malaysian shares from Trader. Buy or sell ${symbol} in the Moomoo app instead.` : null);

/** Order form for a Moomoo account. It writes the order, and the review dialog sends it. */
export function LiveOrder({ account, picker, instrument, last, draft, up }: { account: MoomooAccount; picker: ReactNode; instrument: Instrument; last: number; draft: Draft; up: (p: Partial<Draft>) => void }) {
  const s = useApp(), [busy, setBusy] = useState(false), type = draft.type === "stop" ? "limit" : draft.type === "plan" ? "market" : draft.type;
  const entry = type === "market" ? last : draft.price ?? last, protect = account.real && draft.side === "buy";
  const review = async () => {
    setBusy(true);
    const t = await attempt(() => api<LiveTicket>("moomoo/tickets", "POST", { account_id: account.id, symbol: instrument.symbol, side: draft.side, type, qty: draft.qty, price: type === "limit" ? draft.price : null, stop_loss: protect ? draft.stop : null }));
    setBusy(false);
    if (t) { s.set({ reviewing: t.id }); s.loadMoomoo(); }
  };
  const blocked = byHand(instrument.symbol, account.real);
  if (blocked) return <div className="ticket">{picker}<Note>{blocked}</Note><p className="muted">To practise with it here, choose a simulation account.</p></div>;
  return (
    <form className="ticket" onSubmit={(e) => { e.preventDefault(); review(); }}>
      {picker}
      <div className="sides" role="group" aria-label="Side"><button type="button" className="buy" aria-pressed={draft.side === "buy"} onClick={() => up({ side: "buy", stop: null, target: null })}>Buy</button><button type="button" className="sell" aria-pressed={draft.side === "sell"} onClick={() => up({ side: "sell", stop: null, target: null })}>Sell</button></div>
      <Segmented<Draft["type"]> label="Order type" value={type} onChange={(v) => up({ type: v, price: v !== "limit" ? null : draft.price ?? Number(last.toPrecision(6)) })} options={[["market", "Market"], ["limit", "Limit"], ...(account.real ? [] : [["plan", "Step plan"] as const])]} />
      {type === "limit" && <Field label="Limit price" info="Fills at this price or better."><NumberInput label="Limit price" value={draft.price} min={0} onChange={(v) => up({ price: v })} unit={instrument.currency} /></Field>}
      <Field label="Quantity" hint={instrument.lot >= 100 ? `Traded in lots of ${instrument.lot}` : undefined}><NumberInput label="Quantity" value={draft.qty} min={0} onChange={(v) => up({ qty: v })} /></Field>
      {protect && <Field label="Stop loss" info="Once the buy fills, the app places a stop order for the same shares at Moomoo. It stays there when this app is closed."><NumberInput label="Stop loss" value={draft.stop} min={0} onChange={(v) => up({ stop: v })} placeholder="None" />{!draft.stop && <small>Without one, you type a confirmation before the order is sent.</small>}</Field>}
      <dl className="summary"><div><dt>Order value</dt><dd>{draft.qty ? money(entry * draft.qty, instrument.currency) : ""}</dd></div>
        {protect && <div><dt>Loss if stopped</dt><dd className="down">{draft.stop && draft.qty && draft.stop < entry ? money((draft.stop - entry) * draft.qty, instrument.currency) : ""}</dd></div>}</dl>
      {!!draft.target && <p className="hint">Moomoo can't link a take profit to a stop loss, so the target of {price(draft.target)} isn't part of this order.</p>}
      {!account.real && !!draft.stop && <p className="hint">Moomoo's Paper Trading accounts don't take stop orders, so the stop loss of {price(draft.stop)} isn't part of this order.</p>}
      <Button type="submit" kind="primary" busy={busy} disabled={!draft.qty || (type === "limit" && !draft.price)}>Review order</Button>
      <p className="muted center">{account.real ? "Real money. Nothing is sent until you approve it." : "Moomoo Paper Trading account. No real money."}</p>
    </form>
  );
}

/** The only place an order can be approved. */
export function ReviewOrder({ id }: { id: number }) {
  const s = useApp(), [t, setT] = useState<LiveTicket>(), [busy, setBusy] = useState(false), [problem, setProblem] = useState("");
  const [checks, setChecks] = useState<OrderChecks>(), [checking, setChecking] = useState(""), [typed, setTyped] = useState("");
  const load = () => attempt(async () => setT((await api<LiveTicket[]>("moomoo/tickets")).find((x) => x.id === id)));
  useEffect(() => { load(); }, [id]);
  const guarded = t?.env === "real" && t.side === "buy" && t.status === "waiting";
  const check = async () => { setChecks(undefined); setChecking(""); try { setChecks(await api(`moomoo/tickets/${id}/checks`)); } catch (e) { setChecking((e as Error).message); } };
  useEffect(() => { if (guarded) check(); }, [id, guarded]);
  const { data: now } = usePolled<{ price: number; bid?: number | null; ask?: number | null; source: string }>(() => (t ? api(`moomoo/quote?symbol=${encodeURIComponent(t.symbol)}`) : new Promise(() => {})), t?.symbol ?? "", 10000);
  const close = () => s.set({ reviewing: null });
  if (!t) return null;
  const done = () => { s.loadMoomoo(); close(); };
  const approve = async () => {
    setBusy(true); setProblem("");
    try {
      const r = await api<LiveTicket>(`moomoo/tickets/${id}/approve`, "POST", { typed: typed || null, seen: true });
      s.toast(r.status === "filled" ? `${r.side === "buy" ? "Bought" : "Sold"} ${amount(r.symbol, r.filled)} at ${price(r.fill_price)}` : r.status === "sent" ? "Order sent to Moomoo" : r.message ?? STATUS[r.status], ["failed", "unclear"].includes(r.status) || r.stop_state === "failed");
      done();
    } catch (e) { setProblem((e as Error).message); await load(); if (guarded) check(); }
    setBusy(false);
  };
  const same = (x: string) => x.trim().replace(/\s+/g, " ").toLowerCase();
  const ready = !guarded || (!!checks && !checks.refused.length && (!checks.accept.length || same(typed) === same(checks.phrase)));
  const real = t.env === "real", value = t.price * t.qty * t.multiplier, option = parseOption(t.symbol);
  return <Modal title={real ? "Approve this real order?" : "Approve this Paper Trading order?"} onClose={close} actions={t.status === "waiting" ? <>
    <Button onClick={() => attempt(async () => { await api(`moomoo/tickets/${id}/dismiss`, "POST"); done(); }, "Order dismissed")}>Dismiss</Button>
    <Button kind={t.side} busy={busy} disabled={!ready} onClick={approve}>{real ? "Send real order" : "Send Paper Trading order"}</Button></> : <Button onClick={done}>Close</Button>}>
    <p className="review-lead">{line(t)}</p><p className="row wrap"><Kind real={real} /><span className="muted">{t.label}{!option && `. ${t.name}`}</span></p>
    <dl className="summary"><div><dt>Order type</dt><dd>{t.type === "limit" ? `Limit at ${price(t.price)}, good for today` : "Market, good for today"}</dd></div>
      <div><dt>Price now</dt><dd>{now ? `${now.bid && now.ask ? `${price(now.bid)} to sell, ${price(now.ask)} to buy` : price(now.price)} (${now.source})` : "Checking"}</dd></div>
      <div><dt>{t.type === "limit" ? "Order value" : "About"}</dt><dd>{money(value, t.currency)}</dd></div>
      {option && t.side === "buy" && <><div><dt>Most you can lose</dt><dd>{money(value, t.currency)}, plus fees</dd></div><div><dt>Break-even on {day(option.expiry)}</dt><dd>{option.underlying} at {price(option.strike + (option.kind === "call" ? 1 : -1) * t.price)}</dd></div></>}
      {!option && t.side === "buy" && <div><dt>Stop loss</dt><dd>{t.stop_loss ? `${price(t.stop_loss)}, about ${money((t.price - t.stop_loss) * t.qty, t.currency)} at risk` : t.watch_stop ? `${price(t.watch_stop)}, watched by Trader` : "None"}</dd></div>}
      {!!t.target && <div><dt>Take profit</dt><dd>{price(t.target)}, watched by Trader</dd></div>}</dl>
    {t.reason && <p><b>Why:</b> {t.reason}</p>}
    {option && t.side === "buy" && <p className="muted">Sell it before the market closes on {day(option.expiry)} to keep what it's worth. If it's worth something at the end, Moomoo can turn each contract into {option.kind === "call" ? "buying" : "selling"} {t.multiplier} {option.underlying} at {price(option.strike)}, about {money(option.strike * t.multiplier, t.currency)}.</p>}
    {t.source === "ai" && <p className="muted">Written by the assistant.</p>}
    {t.side === "buy" && (!!t.watch_stop || !!t.target) && <p className="muted">When the price reaches {t.watch_stop && t.target ? "the stop loss or take profit" : t.target ? "the take profit" : "the stop loss"}, Trader writes a sell order for you to approve. It can only do that while it's running.</p>}
    {t.type === "market" && <p className="muted">A market order fills at whatever price is available, which can differ from the one above.</p>}
    {!!t.stop_loss && <p className="muted">Approving also approves the stop loss. It goes in after the whole buy fills, while Trader is open. A stop can fill below its price when the market moves fast.</p>}
    {t.status !== "waiting" && <Note>{STATUS[t.status]}. {t.message}</Note>}
    {guarded && <Checks checks={checks} error={checking} again={check} typed={typed} setTyped={setTyped} />}{problem && <div role="alert"><Note kind="bad">{problem}</Note></div>}
  </Modal>;
}

/** How a real buy measures up against the limits, and what the user has to accept. */
function Checks({ checks: c, error, again, typed, setTyped }: { checks?: OrderChecks; error: string; again: () => void; typed: string; setTyped: (v: string) => void }) {
  if (error) return <Note kind="bad"><div className="row wrap">{error}<Button small onClick={again}>Check again</Button></div></Note>;
  if (!c) return <p className="row muted" role="status"><span className="spinner" />Checking your limits for real money</p>;
  return <section className="checks" aria-label="Limits for real money">
    {!!c.rows.length && <dl className="summary">{c.rows.map((r) => <div key={r.name}><dt>{r.name}</dt><dd className={r.over ? "down" : ""}>{percent(r.percent, 1)} <span className="muted">of {r.limit}%</span></dd></div>)}</dl>}
    {c.refused.map((x) => <Note key={x} kind="bad">{x}</Note>)}
    {c.warnings.map((x) => <Note key={x}>{x}</Note>)}
    {c.notes.map((x) => <p key={x} className="muted">{x}</p>)}
    {!c.refused.length && !!c.accept.length && <>{c.accept.map((x) => <Note key={x}>{x}</Note>)}
      <Field label={`To buy anyway, type “${c.phrase}”`}><TextInput label={`Type ${c.phrase}`} value={typed} onChange={setTyped} maxLength={60} /></Field></>}
  </section>;
}

/** Where a real account stands against its limits. */
function Limits({ id }: { id: string }) {
  const { data: d, error } = usePolled<AccountLimits>(() => api(`moomoo/accounts/${id}/limits`), `limits|${id}`, 60000);
  if (!d) return error ? <Note kind="bad">Trader can't check your limits for real money: {error}</Note> : null;
  const rows: [string, number, number, boolean, string][] = [...(d.losses ? ([["Lost today", d.losses.day], ["Lost this week", d.losses.week]] as const).map(([k, x]): [string, number, number, boolean, string] => [k, x.percent, x.limit, x.hit, `Result ${signedMoney(x.result, "MYR")}`]) : []),
    ["Open risk", d.open.percent, d.open.limit, d.open.percent > d.open.limit, d.open.loose ? `Not counted: ${money(d.open.loose, "MYR", 0)} without a stop loss` : "Lost if every stop loss were hit"]];
  return <>
    {d.paused && <Note kind="bad">{d.paused}</Note>}{d.problem && <Note>Trader can't work out this account's losses: {d.problem} Until it can, every real buy asks you to type a confirmation.</Note>}
    <section className="panel pad loss-limit" aria-label="Limits for real money">{rows.map(([name, value, limit, hit, note]) => { const share = hit ? 100 : Math.min(100, (100 * value) / limit); return <div key={name}><div className="row between"><b>{name}</b><span>{percent(value, 1)} of {limit}%</span></div>
      <div className="meter" role="meter" aria-label={`${name}, share of the limit used`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(share)}><i className={share >= 75 ? "high" : ""} style={{ width: `${share}%` }} /></div><small className="muted">{note}</small></div>; })}
      {d.losses && <div><div className="row between"><b>Losses in a row</b><span>{d.losses.streak.count} of {d.losses.streak.limit}</span></div><small className="muted">Buying pauses until 8 am at {d.losses.streak.limit}</small></div>}</section></>;
}

function Tickets({ rows, reload }: { rows: LiveTicket[]; reload: () => void }) {
  const s = useApp();
  return <Table label="Orders from this app" rows={rows} id={(t) => t.id} empty="Orders you write here or ask the assistant for show up in this list." columns={[
    { key: "time", title: "Time", cell: (t) => when(t.created), sort: (t) => t.created }, { key: "what", title: "Order", cell: line }, { key: "kind", title: "", cell: (t) => <Kind real={t.env === "real"} /> },
    { key: "price", title: "Price", num: true, cell: (t) => (t.fill_price ? price(t.fill_price) : t.type === "limit" ? price(t.price) : "Market") },
    { key: "stop", title: "Stop loss", cell: (t) => t.stop_loss ? <span className={["failed", "unclear"].includes(t.stop_state ?? "") ? "error" : ""} title={t.stop_message ?? undefined}>{price(t.stop_loss)}{t.stop_state && `, ${STOP[t.stop_state]}`} {t.stop_state === "failed" && <Button small onClick={() => attempt(async () => { await api(`moomoo/tickets/${t.id}/stop`, "POST"); reload(); })}>Try again</Button>}</span> : <span className="muted">None</span> },
    { key: "by", title: "Written by", cell: (t) => (sourceName(t.source)) },
    { key: "status", title: "Status", cell: (t) => t.status === "waiting" ? <Button small kind="primary" onClick={() => s.set({ reviewing: t.id })}>Review</Button> : <span className={`chip ${t.status === "filled" ? "filled" : ["failed", "unclear"].includes(t.status) ? "rejected" : ""}`} title={t.message ?? undefined}>{STATUS[t.status]}</span> }]} />;
}

export function MoomooAccounts() {
  const s = useApp(), m = s.moomoo, [picked, setPicked] = useState<string>(), [cancel, setCancel] = useState<{ id: string; text: string } | null>(null);
  const id = m?.accounts.find((a) => a.id === picked)?.id ?? m?.accounts[0]?.id;
  const { data: a, error, reload } = usePolled<MoomooDetail | null>(() => (id ? api(`moomoo/accounts/${id}`) : Promise.resolve(null)), `${id}|${s.moomooTurn > 0}`, 15000);
  const { data: tickets = [], reload: again } = usePolled<LiveTicket[]>(() => api("moomoo/tickets"), `tickets|${m?.waiting}|${s.reviewing}`, 10000);
  const { data: running, reload: runsAgain } = usePolled<RunList>(() => api("moomoo/strategies"), `runs|${m?.waiting}|${s.reviewing}|${s.busy?.runs}`, 10000);
  const { rows: plans, reload: plansAgain } = usePlans("paper");
  const tab = s.moomooTab, setTab = (moomooTab: typeof tab) => s.set({ moomooTab });
  if (!m) return <div className="loading"><span className="spinner" /></div>;
  if (!m.on) return <div className="empty tall"><Icon name="accounts" size={28} /><h3>Connect Moomoo</h3><p>See your Moomoo accounts here and place orders that you approve one by one. Start with Moomoo's Paper Trading account.</p><Button kind="primary" onClick={() => s.set({ view: "settings" })}>Set up in Settings</Button></div>;
  const waiting = tickets.filter((t) => t.status === "waiting"), trouble = tickets.filter((t) => t.stop_state === "failed" || t.stop_state === "gone" || t.stop_state === "unclear" || t.status === "unclear");
  const sell = (p: MoomooPosition) => { if (parseOption(p.symbol)) return s.set({ pendingOption: { symbol: p.symbol, side: "sell" }, view: "options" }); s.set({ symbol: p.symbol, interval: "1d", view: "chart", side: "order", sideOpen: true, brokerId: id }); };
  return <>
    {!m.connected && <Note><div className="row wrap">{m.message}<Button small onClick={() => attempt(s.loadMoomoo)}>Try again</Button></div></Note>}
    {trouble.map((t) => <Note key={t.id} kind="bad">{t.status === "unclear" ? `${line(t)}: ${t.message}` : `The stop loss for ${line(t).toLowerCase()} is ${STOP[t.stop_state!]}. ${t.stop_message ?? ""}`}</Note>)}
    {!!waiting.length && <section className="panel pad tickets" aria-label="Waiting for your approval"><h2>Waiting for your approval</h2>{waiting.map((t) => <div key={t.id} className="ticket-row"><div><b>{line(t)} at {t.type === "limit" ? price(t.price) : "market price"}</b><small>{t.source === "ai" ? "From the assistant. " : ""}{t.reason ?? t.label}</small></div><Kind real={t.env === "real"} /><Button small kind="primary" onClick={() => s.set({ reviewing: t.id })}>Review</Button></div>)}</section>}
    {running && <Today list={running} />}
    {!!m.accounts.length && <div className="account-picker" role="group" aria-label="Choose an account">{m.accounts.map((x) => <button key={x.id} type="button" aria-pressed={x.id === id} onClick={() => setPicked(x.id)}><span>{x.real ? "Real money" : "No real money"}</span><b>{x.label}</b></button>)}</div>}
    {m.connected && !m.accounts.length && <p className="empty">OpenD is connected, but this login has no securities accounts.</p>}
    {error && <Note kind="bad">{error}</Note>}
    {a && <div className="stats">{([["Account value", a.total], ["Cash", a.cash], ["Invested", a.invested], ["Buying power", a.power]] as const).map(([k, v]) => <div className="stat" key={k}><span>{k}</span><b>{v === null ? "Not available" : money(v, a.currency)}</b></div>)}</div>}
    {a?.real && <Limits id={a.id} />}
    {a && a.positions.length > 1 && new Set(a.positions.map((p) => p.currency)).size === 1 && <section className="panel pad holdings"><h2>What you hold</h2><Allocation currency={a.positions[0].currency} parts={a.positions.map((p) => ({ name: named(p.symbol), value: Math.abs(p.value ?? 0) }))} /></section>}
    <section className="panel"><Tabs label="Moomoo details" value={tab} onChange={setTab} options={[["positions", "Positions", a?.positions.length], ["orders", "Today's orders", a?.orders.length], ["app", "Orders from this app", tickets.length], ["runs", "Strategies", running?.runs.filter((r) => r.active).length], ["plans", "Step plans", plans.filter((p) => p.active).length]]} />
      {tab === "positions" && <Table label="Positions" rows={a?.positions ?? []} id={(p) => p.code} empty="No positions in this account." columns={[
        { key: "symbol", title: "Symbol", cell: (p) => <><button type="button" className="link" onClick={() => (parseOption(p.symbol) ? sell(p) : s.set({ symbol: p.symbol, view: "chart" }))}>{named(p.symbol)}</button> {!parseOption(p.symbol) && <small className="muted">{p.name}</small>}</>, sort: (p) => p.symbol },
        { key: "qty", title: "Quantity", num: true, cell: (p) => qty(p.qty) }, { key: "cost", title: "Cost", num: true, cell: (p) => price(p.cost) }, { key: "last", title: "Last", num: true, cell: (p) => price(p.last) },
        { key: "value", title: "Value", num: true, sort: (p) => p.value ?? 0, cell: (p) => (p.value === null ? "" : money(p.value, p.currency)) }, { key: "gain", title: "Profit or loss", num: true, sort: (p) => p.gain ?? 0, cell: (p) => (p.gain === null ? "" : <span className={tone(p.gain)}>{signedMoney(p.gain, p.currency)}</span>) },
        { key: "act", title: "", cell: (p) => <Button small onClick={() => sell(p)}>Trade</Button> }]} />}
      {tab === "orders" && <Table label="Today's orders" rows={a?.orders ?? []} id={(o) => o.id} empty="No orders today." columns={[
        { key: "time", title: "Time", cell: (o) => o.time.slice(5, 16), sort: (o) => o.time }, { key: "symbol", title: "Symbol", cell: (o) => named(o.symbol), sort: (o) => o.symbol }, { key: "side", title: "Order", cell: (o) => `${o.side === "buy" ? "Buy" : "Sell"}, ${o.type}` },
        { key: "qty", title: "Filled", num: true, cell: (o) => `${qty(o.filled)} of ${qty(o.qty)}` }, { key: "price", title: "Price", num: true, cell: (o) => price(o.fill_price || o.trigger || o.price) || "Market" },
        { key: "status", title: "Status", cell: (o) => <span className={`chip ${o.status === "Filled" ? "filled" : o.status === "Rejected" ? "rejected" : ""}`} title={o.message ?? undefined}>{o.status}</span> },
        { key: "act", title: "", cell: (o) => o.open && <Button small onClick={() => setCancel({ id: o.id, text: `${o.side === "buy" ? "Buy" : "Sell"} ${amount(o.symbol, o.qty)}, ${o.type}.` })}>Cancel</Button> }]} />}
      {tab === "app" && <Tickets rows={tickets} reload={again} />}
      {tab === "runs" && <Runs rows={running?.runs ?? []} reload={runsAgain} />}
      {tab === "plans" && <Plans rows={plans} reload={plansAgain} />}</section>
    {cancel && <Confirm title="Cancel this order at Moomoo?" text={`${cancel.text} If it's a stop loss, those shares are no longer protected.`} action="Cancel order" onClose={() => setCancel(null)} onYes={() => attempt(async () => { await api(`moomoo/accounts/${id}/orders/${cancel.id}`, "DELETE"); reload(); }, "Cancel request sent")} />}
  </>;
}

type Limit = "risk_trade" | "risk_share" | "risk_open" | "real_day_loss" | "real_week_loss" | "loss_streak";
const LIMITS: [Limit, string, string, string][] = [
  ["risk_trade", "Risk per trade", "%", "The most one buy may lose at its stop loss. For an option, that is its whole price."],
  ["risk_share", "In one share", "%", "The most one share may take up, counting what you hold, its options, and buys on their way."],
  ["risk_open", "Open risk", "%", "The most you would lose if every stop loss were hit at once. Options count in full."],
  ["real_day_loss", "Loss in a day", "%", "Buying stops until 8 am Malaysian time. Counts all trades, also those you place in the Moomoo app."],
  ["real_week_loss", "Loss in a week", "%", "Buying stops until Monday, 8 am Malaysian time."],
  ["loss_streak", "Losses in a row", "trades", "Buying pauses until 8 am Malaysian time after this many losing trades."],
];
function RealLimits({ m, change }: { m: MoomooStatus; change: (p: Partial<MoomooStatus>, done?: string) => void }) {
  const now = () => Object.fromEntries(LIMITS.map(([k]) => [k, m[k]])) as Record<Limit, number | null>;
  const [v, setV] = useState(now), key = LIMITS.map(([k]) => m[k]).join();
  useEffect(() => setV(now()), [key]);
  const changed = LIMITS.some(([k]) => v[k] !== m[k]), ready = LIMITS.every(([k]) => !!v[k] && (k !== "loss_streak" || Number.isInteger(v[k])));
  return <section className="real-limits" aria-label="Limits for real money"><header className="row between"><h3>Limits for real money <Info about="limits for real money">Percentages are of your whole Moomoo account. They only hold back buys on the real account: selling, simulation and Paper Trading aren't limited. A buy without a stop loss needs a typed confirmation.</Info></h3>
    {changed && <Button small kind="primary" disabled={!ready} onClick={() => change(v as Partial<MoomooStatus>, "Limits saved")}>Save limits</Button>}</header>
    <div className="rows">{LIMITS.map(([k, name, unit, text]) => <div key={k}><span><b>{name}</b><small>{text}</small></span><NumberInput label={name} value={v[k]} min={k === "loss_streak" ? 1 : 0.01} max={k === "loss_streak" ? 50 : 100} unit={unit} onChange={(x) => setV({ ...v, [k]: x })} /></div>)}</div></section>;
}

export function MoomooSetup() {
  const s = useApp(), m = s.moomoo, [busy, setBusy] = useState(false), [ask, setAsk] = useState(false), [port, setPort] = useState<number | null>(null), [largest, setLargest] = useState<number | null>(null), [loss, setLoss] = useState<number | null>(null);
  const [prices, setPrices] = useState<{ market: string; live: boolean }[] | null>(null);
  useEffect(() => { if (m) { setPort(m.port); setLargest(m.largest); setLoss(m.day_loss); } }, [m?.port, m?.largest, m?.day_loss]);
  if (!m) return null;
  const change = async (p: Partial<MoomooStatus>, done?: string) => { setBusy(true); await attempt(async () => s.set({ moomoo: await api("moomoo", "PUT", p) }), done); setBusy(false); };
  return <><h2 className="group">Moomoo</h2><section className="panel pad moomoo-setup">
    <header><div><b>Trade through Moomoo</b><p className="muted">Connects to Moomoo's OpenD program on this computer. Every order needs your approval.</p></div><Switch label="Use Moomoo" on={m.on} onChange={(on) => change({ on })} /></header>
    {desktop && <OpenDSetup connected={m.connected} connect={() => change({ on: true })} />}
    {!desktop && !m.connected && <ol className="setup-steps"><li>Open an account in the Moomoo app if you don't have one.</li><li>Download OpenD from Moomoo's website, under <b>API</b>. Choose the version with a window, not the command line one.</li><li>Open OpenD and log in with your Moomoo account. The first time, Moomoo asks you to complete a questionnaire and agreements.</li><li>Leave OpenD running, then switch this on.</li></ol>}
    {m.on && <>{busy ? <p className="row"><span className="spinner" />Connecting</p> : m.connected ? <p className="row"><Icon name="check" size={16} />Connected. {m.accounts.length} {m.accounts.length === 1 ? "account" : "accounts"} found.</p> : <Note><div className="row wrap">{m.message}<Button small onClick={() => attempt(s.loadMoomoo)}>Try again</Button></div></Note>}
      <div className="rows">
        <div><span><b>Allow real-money orders</b><small>Off means only Moomoo's Paper Trading accounts can be used. To send real orders, also click Unlock in OpenD and enter your trading password there. This app never asks for it.</small></span><Switch label="Allow real-money orders" on={m.real} onChange={(real) => (real ? setAsk(true) : change({ real }, "Real-money orders are off"))} /></div>
        {m.real && <div><span><b>Allow buying options with real money</b><small>The most you can lose on an option is what you pay for it, and losing all of it is common. Try the Paper Trading account for options first.</small></span><Switch label="Allow buying options with real money" on={m.real_options} onChange={(real_options) => change({ real_options }, real_options ? "Options with real money are on" : "Options with real money are off")} /></div>}
        <div><span><b>Largest real buy</b><small>The app refuses real buys above this amount, converted to ringgit.</small></span><span className="row"><NumberInput label="Largest real buy" value={largest} min={1} unit="MYR" onChange={setLargest} />{largest !== m.largest && <Button small kind="primary" disabled={!largest} onClick={() => change({ largest: largest! }, "Limit saved")}>Save</Button>}</span></div>
        <div><span><b>Daily loss limit for strategies <Info about="the daily loss limit">Counts what your strategies on Moomoo made or lost since 8 am Malaysian time, before fees, including shares they still hold. Paper Trading and real accounts are counted apart. It doesn't sell anything: prices can keep falling after it's reached. Raising the limit lets you start strategies again the same day.</Info></b><small>When strategies lose this much in a day, Trader stops them and won't buy in that kind of account until the next day.</small></span><span className="row"><NumberInput label="Daily loss limit" value={loss} min={1} unit="MYR" onChange={setLoss} />{loss !== m.day_loss && <Button small kind="primary" disabled={!loss} onClick={() => change({ day_loss: loss! }, "Limit saved")}>Save</Button>}</span></div>
        <div><span><b>Live prices <Info about="live prices">When Moomoo gives your account live prices for programs, Trader uses them everywhere. Other prices stream from Yahoo Finance. Strategies on Moomoo use its price history when your account includes it. Charts and backtests always use Yahoo's.</Info></b><small>Depends on the quote plan of your Moomoo account.</small>{prices && <span className="live-prices">{prices.map((p) => <span key={p.market} className={`chip ${p.live ? "filled" : ""}`}>{p.market}: {p.live ? "live" : "not included"}</span>)}</span>}</span><Button small disabled={!m.connected} onClick={() => attempt(async () => setPrices(await api("moomoo/prices")))}>Check</Button></div>
        <div><span><b>OpenD port</b><small>Leave at 11111 unless you changed it in OpenD.</small></span><span className="row"><NumberInput label="OpenD port" value={port} min={1} max={65535} onChange={setPort} />{port !== m.port && <Button small kind="primary" disabled={!port} onClick={() => change({ port: port! })}>Save</Button>}</span></div></div>
      {m.real && <RealLimits m={m} change={change} />}</>}
    {ask && <Confirm title="Allow real-money orders?" text={`Orders you approve will then spend real money in your Moomoo account, up to RM${m.largest.toLocaleString()} per buy. Try a Moomoo Paper Trading account first. You can switch this off any time.`} action="Allow real orders" onClose={() => setAsk(false)} onYes={() => change({ real: true }, "Real-money orders are on")} />}
  </section></>;
}
