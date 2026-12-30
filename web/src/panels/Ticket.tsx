import { useEffect, useRef, useState } from "react";
import { api, usePolled } from "../api";
import { money, price, qty as showQty } from "../format";
import { attempt, useApp } from "../store";
import type { Costs, Instrument, Order } from "../types";
import { Button, Field, NumberInput, Segmented, Select } from "../ui";
import { LiveOrder } from "./Moomoo";
import { PlanForm } from "./Plans";

export interface Draft { side: "buy" | "sell"; type: "market" | "limit" | "stop" | "plan"; qty: number | null; price: number | null; stop: number | null; target: number | null }
export const emptyDraft: Draft = { side: "buy", type: "market", qty: null, price: null, stop: null, target: null };

export function Ticket({ instrument, last, draft, setDraft }: { instrument?: Instrument; last?: number; draft: Draft; setDraft: (d: Draft) => void }) {
  const s = useApp();
  const [busy, setBusy] = useState(false), [risk, setRisk] = useState<number | null>(1);
  const account = s.accounts.find((a) => a.id === s.accountId);
  const { data: presets } = usePolled<Record<string, Costs>>(() => api("costs"), "costs"); // crypto and forex have their own
  const up = (p: Partial<Draft>) => setDraft({ ...draft, ...p });
  const filled = useRef("");
  useEffect(() => { // an idea can fill in the ticket; otherwise start fresh, as prices from one symbol mean nothing on another
    if (s.pendingOrder?.symbol === s.symbol) { setDraft({ ...emptyDraft, side: s.pendingOrder.side, stop: s.pendingOrder.stop, target: s.pendingOrder.target, qty: s.pendingOrder.qty ?? null }); s.set({ pendingOrder: null }); }
    else if (filled.current !== s.symbol) setDraft(emptyDraft);
    filled.current = s.symbol;
  }, [s.symbol, s.pendingOrder]);
  if (!instrument || !last) return <p className="empty">Waiting for prices.</p>;
  const live = s.moomoo?.accounts.find((a) => a.id === s.brokerId && a.shares);
  const picker = <Field label="Account"><Select wide label="Account" value={live ? `m${live.id}` : String(account?.id ?? "")} onChange={(v) => s.set(v.startsWith("m") ? { brokerId: v.slice(1) } : { brokerId: null, accountId: +v })}
    options={[...s.accounts.map((a) => [String(a.id), `Simulation: ${a.name} (${a.currency})`] as const), ...(s.moomoo?.accounts ?? []).filter((a) => a.shares).map((a) => [`m${a.id}`, a.label] as const)]} /></Field>;
  const types = <Segmented label="Order type" value={draft.type} onChange={(type) => up({ type, side: "buy", price: null })} options={[["market", "Market"], ["limit", "Limit"], ...(live ? [] : [["stop", "Stop"] as const]), ["plan", "Step plan"]]} />;
  if (draft.type === "plan" && live && !live.real) return <PlanForm where="moomoo" account={live.id} currency={instrument.currency} picker={picker} types={types} instrument={instrument} />;
  if (draft.type === "plan" && !live && account) return <PlanForm where="sim" account={String(account.id)} currency={account.currency} picker={picker} types={types} instrument={instrument} />;
  if (live) return <LiveOrder account={live} picker={picker} instrument={instrument} last={last} draft={draft} up={up} />;
  if (!account) return <p className="empty">Create a simulation account first, under Accounts.</p>;
  const entry = draft.type === "market" ? last : draft.price ?? last, sign = draft.side === "buy" ? 1 : -1;
  const wrong = instrument.currency !== account.currency;
  const atRisk = draft.stop && draft.qty ? sign * (entry - draft.stop) * draft.qty : null;
  const gain = draft.target && draft.qty ? sign * (draft.target - entry) * draft.qty : null;
  const size = () => {
    const each = draft.stop ? sign * (entry - draft.stop) : 0;
    if (!risk || each <= 0) return;
    const c = presets?.[instrument.kind] ?? account.costs, cost = entry * (1 + c.percent / 100 + c.slippage_bps / 10000) + c.per_unit, parts = instrument.fractional && sign > 0, lot = parts ? 0.0001 : instrument.lot;
    let most = (account.buying_power - c.per_order) / cost;
    if (most < 1) most = Math.max(most, Math.min(0.9999, account.buying_power / (cost + entry * 0.0099))); // less than one share has a lower fee
    const n = Number(Math.max(Math.floor(Math.min((account.equity * risk) / 100 / each, most) / lot + 1e-9) * lot, 0).toFixed(4));
    const least = parts && n * entry < 5 ? Math.floor(n) : n;
    if (parts && !least) return s.toast("That risk is too small. The smallest order for part of a share is US$5.", true);
    up({ qty: least });
  };
  const send = async () => {
    setBusy(true);
    await attempt(async () => {
      const o = await api<Order>(`accounts/${account.id}/orders`, "POST", { symbol: instrument.symbol, side: draft.side, type: draft.type, qty: draft.qty, price: draft.type === "market" ? null : draft.price, stop_loss: draft.stop, take_profit: draft.target });
      await s.loadAccounts();
      if (o.status === "rejected") throw new Error(o.reason ?? "The order was rejected.");
      s.toast(o.status === "filled" ? `${o.side === "buy" ? "Bought" : "Sold"} ${showQty(o.qty)} ${o.symbol} at ${price(o.fill_price)}` : draft.type === "market" ? "Order placed. It fills when new prices arrive." : "Order placed");
      setDraft({ ...emptyDraft, side: draft.side });
    });
    setBusy(false);
  };
  return (
    <form className="ticket" onSubmit={(e) => { e.preventDefault(); send(); }}>
      {picker}
      <div className="sides" role="group" aria-label="Side"><button type="button" className="buy" aria-pressed={draft.side === "buy"} onClick={() => up({ side: "buy", stop: null, target: null })}>Buy</button><button type="button" className="sell" aria-pressed={draft.side === "sell"} onClick={() => up({ side: "sell", stop: null, target: null })}>Sell</button></div>
      <Segmented label="Order type" value={draft.type} onChange={(type) => up({ type, price: type === "market" || type === "plan" ? null : draft.price ?? Number(last.toPrecision(6)) })} options={[["market", "Market"], ["limit", "Limit"], ["stop", "Stop"], ["plan", "Step plan"]]} />
      {draft.type !== "market" && <Field label={draft.type === "limit" ? "Limit price" : "Trigger price"} info={draft.type === "limit" ? "Fills at this price or better." : "Becomes a market order once price reaches this level. The fill can be worse than the trigger."}><NumberInput label="Price" value={draft.price} min={0} onChange={(v) => up({ price: v })} unit={instrument.currency} /></Field>}
      <div className="pair">
        <Field label="Stop loss"><NumberInput label="Stop loss" value={draft.stop} min={0} onChange={(v) => up({ stop: v })} placeholder="None" /></Field>
        <Field label="Take profit"><NumberInput label="Take profit" value={draft.target} min={0} onChange={(v) => up({ target: v })} placeholder="None" /></Field>
      </div>
      <Field label="Quantity" hint={instrument.lot >= 100 ? `Traded in lots of ${instrument.lot}` : instrument.fractional ? (draft.side === "buy" ? "Parts of a share are fine, from US$5" : "Parts of a share are fine if you hold them") : undefined}><NumberInput label="Quantity" value={draft.qty} min={0} onChange={(v) => up({ qty: v })} /></Field>
      <div className="sizer"><span>Size it to lose</span><NumberInput label="Percent of account to risk" value={risk} min={0.01} max={100} onChange={setRisk} unit="%" /><Button small disabled={!draft.stop || sign * (entry - draft.stop) <= 0} title={draft.stop ? undefined : "Set a stop loss first"} onClick={size}>Set quantity</Button></div>
      <dl className="summary">
        <div><dt>Order value</dt><dd>{draft.qty ? money(entry * draft.qty, instrument.currency) : ""}</dd></div>
        <div><dt>Loss if stopped</dt><dd className={atRisk && atRisk > 0 ? "down" : ""}>{atRisk ? `${money(-atRisk, instrument.currency)} (${((100 * atRisk) / account.equity).toFixed(1)}%)` : ""}</dd></div>
        <div><dt>Gain at target</dt><dd className={gain && gain > 0 ? "up" : ""}>{gain ? `+${money(gain, instrument.currency)}` : ""}{gain && atRisk && atRisk > 0 ? ` (${(gain / atRisk).toFixed(1)}× risk)` : ""}</dd></div>
        <div><dt>Buying power</dt><dd>{money(account.buying_power, account.currency)}</dd></div>
      </dl>
      {wrong && <p className="hint">{instrument.symbol} trades in {instrument.currency}. Choose or create a {instrument.currency} account.</p>}
      <Button type="submit" kind={draft.side} busy={busy} disabled={wrong || !draft.qty || draft.qty <= 0 || (draft.type !== "market" && !draft.price)}>{draft.side === "buy" ? "Buy" : "Sell"} {draft.qty ? showQty(draft.qty) : ""} {instrument.symbol}</Button>
      <p className="muted center">Simulation only. No real money.</p>
    </form>
  );
}
