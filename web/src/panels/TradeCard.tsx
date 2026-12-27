import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api";
import { money, price, qty as showQty, signedPercent, when } from "../format";
import { attempt, useApp } from "../store";
import type { Account, LiveTicket, Suggestion } from "../types";
import { Button, Field, Icon, NumberInput, Select } from "../ui";
import { line, STATUS, STOP } from "./Moomoo";

export type Card = { suggestion: number } | { ticket: number };
export const TradeCard = ({ card }: { card: Card }) => ("ticket" in card ? <TicketCard id={card.ticket} /> : <SuggestionCard id={card.suggestion} />);

/** What happened to an order at Moomoo, and the way to its approval. */
function TicketState({ t }: { t: LiveTicket }) {
  const s = useApp(), waiting = t.status === "waiting", bad = ["failed", "unclear"].includes(t.status), loose = ["failed", "unclear", "gone"].includes(t.stop_state ?? "");
  return <>
    <p className={`card-state ${bad ? "bad" : ""}`}><Icon name={bad ? "warn" : waiting ? "history" : "check"} size={15} /><span>{t.status === "filled" ? `${t.side === "buy" ? "Bought" : "Sold"} ${showQty(t.filled)} at ${price(t.fill_price)}` : STATUS[t.status]}. {t.label}.{t.message && ` ${t.message}`}</span></p>
    {t.status === "filled" && t.stop_state && <p className={`card-state ${loose ? "bad" : ""}`}><Icon name={loose ? "warn" : "check"} size={15} /><span>Stop loss {STOP[t.stop_state]}.</span></p>}
    {waiting && <Button kind="primary" onClick={() => s.set({ reviewing: t.id })}>Review order</Button>}
  </>;
}

/** Looks again while an order is on its way, and when the approval dialog closes. */
function useCard<T>(load: () => Promise<T | undefined>, pending: (v: T) => boolean) {
  const [value, setValue] = useState<T>(), [error, setError] = useState(""), fn = useRef(load), turn = useRef(0), dialog = useApp((s) => s.reviewing);
  fn.current = load;
  const reload = useCallback(async () => {
    const mine = ++turn.current;
    try { const v = await fn.current(); if (mine === turn.current) { setValue(v); setError(""); } return v; } catch (e) { if (mine === turn.current) setError((e as Error).message); }
  }, []);
  const busy = value !== undefined && pending(value);
  useEffect(() => { if (dialog === null) reload(); }, [dialog]);
  useEffect(() => { if (!busy) return; const t = setInterval(() => !document.hidden && reload(), 10000); return () => clearInterval(t); }, [busy]);
  return { value, error, reload, setValue: (v: T) => { turn.current++; setValue(v); } };
}
const moving = (t: LiveTicket) => ["waiting", "sending", "sent", "unclear"].includes(t.status) || (t.status === "filled" && ["waiting", "sending"].includes(t.stop_state ?? ""));

function TicketCard({ id }: { id: number }) {
  const { value: t } = useCard(async () => (await api<LiveTicket[]>("moomoo/tickets")).find((x) => x.id === id), moving);
  if (!t) return null;
  return <section className="trade-card" aria-label={line(t)}><header><b>{line(t)}</b><span className={`money ${t.env === "real" ? "real" : ""}`}>{t.env === "real" ? "Real money" : "Paper Trading"}</span></header>
    <p className="muted">{t.type === "limit" ? `Limit at ${price(t.price)}` : "Market order"}, {money(t.price * t.qty * t.multiplier, t.currency)}</p><TicketState t={t} /></section>;
}

function SuggestionCard({ id }: { id: number }) {
  const app = useApp(), [account, setAccount] = useState<string>(), [typed, setTyped] = useState<number | null>(), [asking, setAsking] = useState(false), [busy, setBusy] = useState(false), [problem, setProblem] = useState("");
  const { value: v, error, reload, setValue } = useCard<Suggestion>(() => {
    const s = useApp.getState(), q = new URLSearchParams({ prefer: s.brokerId ? `m${s.brokerId}` : String(s.accountId ?? "") });
    if (account) q.set("account", account);
    return api(`suggestions/${id}?${q}`);
  }, (x) => (x.ticket ? moving(x.ticket) : x.order?.status === "open"));
  useEffect(() => { if (account) reload(); }, [account]);
  if (!v) return error ? <p className="error" role="alert">{error}</p> : <section className="trade-card"><span className="spinner" /></section>;
  const p = v.plan, buy = v.side === "buy", verb = buy ? "Buy" : "Sell", where = v.accounts.find((a) => a.key === p?.account), moomoo = !!p?.account.startsWith("m");
  const entry = p?.entry ?? v.price ?? v.seen, n = typed === undefined ? p?.qty ?? null : typed, away = (x: number) => signedPercent((100 * (x - entry)) / entry, 1);
  const risk = v.stop_loss && !p?.holding ? Math.abs(entry - v.stop_loss) : null, gain = v.take_profit && !p?.holding ? Math.abs(v.take_profit - entry) : null;
  const pick = (key: string) => { setAccount(key); setTyped(undefined); setAsking(false); setProblem(""); };

  const send = async (shown: Suggestion) => {
    const r = await api<Suggestion>(`suggestions/${id}/place`, "POST", { account: shown.plan!.account, qty: n, seen: shown.plan!.price });
    setValue(r); setAsking(false); setTyped(undefined);
    if (r.ticket) { app.set({ reviewing: r.ticket.id }); app.loadMoomoo().catch(() => {}); } else app.loadAccounts().catch(() => {});
  };
  /** Prices may be old by now, so the figures to confirm are always fresh. A Moomoo order is confirmed in its own dialog. */
  const first = async () => {
    setBusy(true); setProblem("");
    const fresh = await reload();
    if (fresh?.plan && !fresh.plan.problem && n) {
      if (typed === undefined) setTyped(n); // what the button said is what gets confirmed
      if (moomoo) await send(fresh).catch((e) => setProblem((e as Error).message)); else setAsking(true);
    }
    setBusy(false);
  };
  const confirm = async () => {
    setBusy(true); setProblem("");
    try { await send(v); } catch (e) { setProblem((e as Error).message); await reload(); }
    setBusy(false);
  };
  const open = () => attempt(async () => { const a = await api<Account>("accounts", "POST", { name: `Practice ${v.currency}`, currency: v.currency, cash: 10000 }); await app.loadAccounts(); pick(String(a.id)); });

  return (
    <section className="trade-card" aria-label={`Suggested trade: ${verb} ${v.symbol}`}>
      <header><b><span className={buy ? "up" : "down"}>{verb}</span> {v.symbol}</b><small className="muted">{v.name !== v.symbol && v.name}</small></header>
      <dl className="card-levels">
        <div><dt>{v.type === "market" ? (p ? "Price now" : "Suggested at") : v.type === "limit" ? "Limit" : "Trigger"}</dt><dd>{price(entry)}</dd><small>{v.type === "market" ? v.currency : p ? `now ${price(p.price)}` : v.currency}</small></div>
        {v.stop_loss && <div><dt>Stop loss</dt><dd>{price(v.stop_loss)}</dd><small className="down">{away(v.stop_loss)}</small></div>}
        {v.take_profit && <div><dt>Take profit</dt><dd>{price(v.take_profit)}</dd><small className="up">{away(v.take_profit)}</small></div>}
      </dl>
      {v.ticket && <TicketState t={v.ticket} />}
      {v.order && <p className={`card-state ${v.order.status === "rejected" ? "bad" : ""}`}><Icon name={v.order.status === "filled" ? "check" : v.order.status === "open" ? "history" : "warn"} size={15} /><span>
        {v.order.status === "filled" ? `${buy ? "Bought" : "Sold"} ${showQty(v.order.qty)} at ${price(v.order.fill_price)}` : v.order.status === "open" ? (v.type === "market" ? `Placed for ${showQty(v.order.qty)}. It fills when new prices arrive` : `Placed for ${showQty(v.order.qty)}. It waits for the price`) : v.order.reason ?? "Not placed"}. Simulation: {v.order.account_name}.</span></p>}
      {v.can_place && !p && <><p className="hint">You have no {v.currency} simulation account for this.</p>{/^[A-Z]{3}$/.test(v.currency) && <Button onClick={open}>Create a {v.currency} simulation account</Button>}{v.accounts.map((a) => <Button key={a.key} onClick={() => pick(a.key)}>Use {a.label}</Button>)}</>}
      {p && <>
        <div className="card-fields">
          <Field label="Account"><Select wide label="Account" value={p.account} disabled={asking || busy} onChange={pick} options={v.accounts.map((a) => [a.key, a.label] as const)} /></Field>
          <Field label="Quantity">{asking ? <span className="input fixed">{n && showQty(n)}</span> : <NumberInput label="Quantity" value={n} min={0} onChange={setTyped} />}</Field>
        </div>
        {!!n && <dl className="summary">
          <div><dt>Order value</dt><dd>{money(entry * n, v.currency)}</dd></div>
          {risk && <div><dt>Loss if stopped</dt><dd className="down">{money(-risk * n, v.currency)}{!!p.equity && ` (${((100 * risk * n) / p.equity).toFixed(1)}%)`}</dd></div>}
          {gain && <div><dt>Gain at target</dt><dd className="up">+{money(gain * n, v.currency)}{risk && ` (${(gain / risk).toFixed(1)}× risk)`}</dd></div>}
        </dl>}
        {p.notes.map((x) => <p key={x} className="hint">{x}</p>)}
        {(problem || p.problem) && <p className="error" role="alert">{problem || p.problem}</p>}
        {asking ? <div className="row"><Button onClick={() => { setAsking(false); setProblem(""); }}>Back</Button><Button className="grow" kind={v.side} busy={busy} disabled={!!p.problem} onClick={confirm}>Confirm: {verb.toLowerCase()} {showQty(n!)} {v.symbol}</Button></div>
          : <Button kind={v.side} busy={busy} disabled={!n || n <= 0 || !!p.problem} onClick={first}>{verb} {n ? showQty(n) : ""} {v.symbol}</Button>}
        <small className="muted center">{where?.real ? "Real money. You approve it in the next step." : moomoo ? "Moomoo Paper Trading account. You approve it in the next step." : asking ? "Simulation only. No real money." : `Suggested ${when(v.created)}. You confirm before it's placed.`}</small>
      </>}
    </section>
  );
}
