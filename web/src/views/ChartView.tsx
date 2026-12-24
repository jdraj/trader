import { useMemo, useState } from "react";
import { api, usePolled } from "../api";
import PriceChart, { studyLabel, type ChartLine, type Marker } from "../charts/PriceChart";
import { price, signedPercent, toChartTime, tone } from "../format";
import { useLiveBar, useTick } from "../live";
import { Assistant } from "../panels/Assistant";
import { Orders, Positions } from "../panels/Orders";
import { Ticket, emptyDraft, type Draft } from "../panels/Ticket";
import { Watchlist } from "../panels/Watchlist";
import { INTERVALS, attempt, useApp } from "../store";
import type { ChartData, Order, Params, Study } from "../types";
import { Button, Icon, Info, Menu, Modal, NumberInput, Segmented, Select, Tabs } from "../ui";

const NONE = { levels: [], trends: [] };

function StudySettings({ study, onSave, onClose }: { study: Study; onSave: (p: Params) => void; onClose: () => void }) {
  const [p, set] = useState(study.params), item = useApp((s) => s.catalog.find((c) => c.name === study.name));
  const ok = Object.values(p).every((v) => typeof v === "string" || (v > 0 && v <= 1000));
  return <Modal title={item?.label ?? study.name} onClose={onClose} actions={<><Button onClick={onClose}>Cancel</Button><Button kind="primary" disabled={!ok} onClick={() => { onSave(p); onClose(); }}>Add to chart</Button></>}>
    <div className="grid-2">{Object.entries(p).map(([k, v]) => <label key={k} className="field"><span className="field-label">{k[0].toUpperCase() + k.slice(1)}</span>
      {k === "source" ? <Select label="Source" value={String(v)} onChange={(x) => set({ ...p, source: x })} options={["close", "open", "high", "low", "hl2", "volume"].map((x) => [x, x])} /> : <NumberInput label={k} value={v as number} min={0.1} max={1000} onChange={(x) => set({ ...p, [k]: x ?? 0 })} />}</label>)}</div>
  </Modal>;
}

export default function ChartView() {
  const s = useApp();
  const [draft, setDraft] = useState<Draft>(emptyDraft), [bottom, setBottom] = useState<"positions" | "orders" | "history">("positions"), [adding, setAdding] = useState<Study | null>(null);
  const key = JSON.stringify([s.symbol, s.interval, s.studies]);
  const { data, error, reload } = usePolled<ChartData>((sig) => api("chart", "POST", { symbol: s.symbol, interval: s.interval, indicators: s.studies }, sig), key, s.interval === "1m" ? 15000 : 30000);
  // While new indicators load, keep showing the chart that's already there.
  const [held, setHeld] = useState<ChartData | undefined>();
  if (data && data !== held) setHeld(data);
  const shown = data ?? (held?.instrument.symbol === s.symbol && !error ? held : undefined);
  const tick = useTick(s.symbol), bar = useLiveBar(shown, s.interval, tick);
  const account = s.accounts.find((a) => a.id === s.accountId);
  const { data: orders = [] } = usePolled<Order[]>(() => (account ? api(`accounts/${account.id}/orders`) : Promise.resolve([])), `${account?.id}|${s.ordersTurn}`);
  const [heldOrders, setHeldOrders] = useState<{ id?: number; rows: Order[] }>({ rows: [] });
  if (orders.length && (heldOrders.rows !== orders)) setHeldOrders({ id: account?.id, rows: orders });
  const list = orders.length ? orders : heldOrders.id === account?.id && account?.stats.n ? heldOrders.rows : orders;
  const open = list.filter((o) => o.status === "open");
  const drawings = s.drawings[s.symbol] ?? NONE;
  const labels = useMemo(() => Object.fromEntries(s.catalog.map((c) => [c.name, c.label])), [s.catalog]);
  const lastPrice = tick?.price ?? shown?.close.at(-1);
  const position = account?.positions.find((p) => p.symbol === s.symbol);

  const protect = (role: "stop" | "target", at: number) => attempt(async () => {
    const now = (r: string) => open.find((o) => o.symbol === s.symbol && o.role === r)?.price ?? null;
    try { await api(`accounts/${account!.id}/protect`, "POST", { symbol: s.symbol, stop_loss: role === "stop" ? at : now("stop"), take_profit: role === "target" ? at : now("target") }); }
    finally { await s.loadAccounts(); reload(); }
    s.toast(`${role === "stop" ? "Stop loss" : "Take profit"} moved to ${price(at)}`);
  });
  const moveAlert = (id: number, at: number) => attempt(async () => {
    try { await api(`alerts/${id}`, "PUT", { symbol: s.symbol, spec: { kind: "price", side: at > (lastPrice ?? at) ? "above" : "below", value: at } }); } finally { await s.loadAlerts(); }
  }, `Alert moved to ${price(at)}`);
  const lines: ChartLine[] = [
    ...(position ? [{ id: "pos", price: position.avg_price, label: position.qty > 0 ? "Long" : "Short", color: "entry" as const }] : []),
    ...open.filter((o) => o.symbol === s.symbol && o.price).map((o) => ({ id: `o${o.id}`, price: o.price!, label: o.role === "stop" ? "Stop loss" : o.role === "target" ? "Take profit" : `${o.side === "buy" ? "Buy" : "Sell"} ${o.type}`, color: (o.role === "stop" ? "stop" : o.role === "target" ? "target" : "entry") as ChartLine["color"], onDrag: o.role === "stop" || o.role === "target" ? (v: number) => protect(o.role as "stop", v) : undefined })),
    ...(draft.price && draft.type !== "market" ? [{ id: "dp", price: draft.price, label: "New order", color: "entry" as const, onDrag: (v: number) => setDraft({ ...draft, price: v }) }] : []),
    ...(draft.stop ? [{ id: "ds", price: draft.stop, label: "New stop", color: "stop" as const, onDrag: (v: number) => setDraft({ ...draft, stop: v }) }] : []),
    ...(draft.target ? [{ id: "dt", price: draft.target, label: "New target", color: "target" as const, onDrag: (v: number) => setDraft({ ...draft, target: v }) }] : []),
    ...(s.aiLevels[s.symbol] ?? []).map((l, i) => ({ id: `a${i}`, price: l.price, label: l.label, color: "ai" as const })),
    ...(s.alerts ?? []).flatMap((a) => (a.active && a.symbol === s.symbol && a.spec.kind === "price" ? [{ id: `n${a.id}`, price: a.spec.value, label: "Alert", color: "alert" as const, onDrag: (v: number) => moveAlert(a.id, v) }] : [])),
    ...drawings.levels.map((l, i) => ({ id: `l${i}`, price: l.price, label: l.label, color: "level" as const, onDrag: (v: number) => s.draw(s.symbol, { ...drawings, levels: drawings.levels.map((x, n) => (n === i ? { ...x, price: v } : x)) }) })),
  ];
  const test = s.shownTrades?.symbol === s.symbol && s.shownTrades.interval === s.interval ? s.shownTrades : null;
  const markers = useMemo<Marker[]>(() => {
    if (test) return test.trades.flatMap((t) => { const long = t.direction === "long"; return [{ time: t.entry_time, buy: long, text: "" }, { time: t.exit_time, buy: !long, text: signedPercent(t.return_percent, 1) }]; });
    if (!shown) return [];
    return list.filter((o) => o.symbol === s.symbol && o.status === "filled").map((o) => ({ time: toChartTime(o.filled_at!, shown.instrument.timezone), buy: o.side === "buy", text: `${o.side === "buy" ? "Bought" : "Sold"} ${o.qty}` }));
  }, [test, list, shown?.instrument, s.symbol]);
  const n = shown?.close.length ?? 0, change = tick?.change_percent ?? (n > 1 ? 100 * (lastPrice! / shown!.close[n - 2] - 1) : null);
  const drawn = drawings.levels.length + drawings.trends.length + (s.aiLevels[s.symbol]?.length ?? 0);
  return (
    <div className={`chart-view ${s.watchOpen ? "" : "no-watch"} ${s.sideOpen ? "" : "no-side"}`}>
      <header className="toolbar">
        <Button kind="ghost" small icon="fold" aria-label={s.watchOpen ? "Hide watchlist" : "Show watchlist"} aria-pressed={s.watchOpen} onClick={() => s.set({ watchOpen: !s.watchOpen })} />
        <button type="button" className="symbol-button" onClick={() => s.set({ searchOpen: "open" })} title="Find a symbol (Ctrl or Cmd + K)"><Icon name="search" size={16} /><b>{s.symbol}</b><span>{shown?.instrument.name}</span></button>
        {shown && lastPrice !== undefined && <div className="last"><b>{price(lastPrice)}</b><small>{shown.instrument.currency}</small><span className={tone(change)}>{signedPercent(change)}</span>{tick && !tick.late && tick.source !== "Demo" && <span className="live-dot" title={`Live from ${tick.source}`}>Live</span>}<Info about="this price">{tick ? `${tick.source === "Demo" ? "Made up" : `Streaming from ${tick.source}`}${tick.late ? ", but this exchange sends free prices late, often by 15 minutes" : ""}. The change is since the last close.` : `${shown.instrument.source}. ${shown.instrument.delay_note} The change is against the previous bar.`}</Info></div>}
        {shown?.instrument.source === "Demo" && <span className="chip warn">Made-up prices</span>}
        {shown?.instrument.kind === "stock" && <Button small icon="company" onClick={() => s.set({ view: "company" })}>Company</Button>}
        <Button small kind="ghost" icon="bell" aria-label={`Set an alert for ${s.symbol}`} title="Set an alert" onClick={() => s.set({ alerting: { symbol: s.symbol } })} />
        <span className="grow" />
        <Segmented small label="Bar size" value={s.interval} options={INTERVALS} onChange={(interval) => s.set({ interval })} />
        <Menu label="Add an indicator" align="right" button={<><Icon name="indicator" size={16} />Indicators</>}>{(close) => <div className="menu-list">{[true, false].map((over) => <div key={String(over)}><h4>{over ? "On the price" : "In its own pane"}</h4>{s.catalog.filter((c) => c.overlay === over).map((c) => <button key={c.name} type="button" onClick={() => { close(); if (Object.keys(c.params).length) setAdding({ name: c.name, params: { ...c.params } }); else s.set({ studies: [...s.studies, { name: c.name, params: {} }] }); }}>{c.label}</button>)}</div>)}</div>}</Menu>
        <div className="tools" role="group" aria-label="Drawing tools">
          <Button kind="ghost" small icon="level" aria-label="Draw a price level" title="Price level: click the chart" aria-pressed={s.mode === "level"} onClick={() => s.set({ mode: s.mode === "level" ? "none" : "level" })} />
          <Button kind="ghost" small icon="trend" aria-label="Draw a trend line" title="Trend line: click two points" aria-pressed={s.mode === "trend"} onClick={() => s.set({ mode: s.mode === "trend" ? "none" : "trend" })} />
          <Button kind="ghost" small icon="trash" aria-label="Clear drawings" title="Clear drawings" disabled={!drawn} onClick={() => { s.draw(s.symbol, NONE); s.set({ aiLevels: { ...s.aiLevels, [s.symbol]: [] } }); }} />
        </div>
        <Button kind={s.sideOpen ? "soft" : "primary"} small icon="spark" aria-label={s.sideOpen ? "Hide side panel" : "Trade or ask AI"} aria-pressed={s.sideOpen} onClick={() => s.set({ sideOpen: !s.sideOpen })} />
      </header>
      {s.watchOpen && <Watchlist />}
      <section className="chart-area panel" aria-label="Chart">
        {test && <div className="chart-banner">Showing {test.trades.length} backtest trades from {test.name}<Button small onClick={() => s.set({ shownTrades: null })}>Hide</Button></div>}
        {s.mode !== "none" && <div className="chart-banner">{s.mode === "level" ? "Click the chart to add price levels. Drag a level to move it." : "Click where the line starts, then where it ends."}<Button small onClick={() => s.set({ mode: "none" })}>Done</Button></div>}
        {shown && n ? <PriceChart data={shown} live={bar} interval={s.interval} theme={s.theme} safeColors={s.safeColors} lines={lines} markers={markers} drawings={drawings} mode={s.mode} labels={labels}
          focusTime={test?.trades.at(-1)?.exit_time ?? null} onDraw={(d) => { s.draw(s.symbol, d); if (s.mode === "trend") s.set({ mode: "none" }); }} onRemoveStudy={(i) => s.set({ studies: s.studies.filter((_, x) => x !== i) })} />
          : error ? <div className="empty tall"><Icon name="warn" size={28} /><h3>No prices for {s.symbol}</h3><p>{error}</p><div className="row"><Button onClick={reload}>Try again</Button><Button onClick={() => s.set({ symbol: "DEMO:TREND" })}>Open demo prices</Button></div></div>
            : <div className="loading"><span className="spinner" /></div>}
      </section>
      <section className="bottom panel" aria-label="Positions and orders">
        <Tabs label="Positions and orders" value={bottom} onChange={setBottom} options={[["positions", "Positions", account?.positions.length], ["orders", "Open orders", open.length], ["history", "History"]]}
          end={account && <Select label="Simulation account" value={String(account.id)} onChange={(v) => s.set({ accountId: +v })} options={s.accounts.map((a) => [String(a.id), `${a.name} (${a.currency})`])} />} />
        {account ? bottom === "positions" ? <Positions account={account} orders={list} /> : bottom === "orders" ? <Orders open rows={open} /> : <Orders rows={list.filter((o) => o.status !== "open")} /> : <p className="empty">Create a simulation account to start trading.</p>}
      </section>
      {s.sideOpen && <aside className="side-panel panel" aria-label="Trade and assistant">
        <Tabs label="Side panel" value={s.side} onChange={(side) => s.set({ side })} options={[["assistant", "Assistant"], ["order", "Place order"]]} />
        {s.side === "order" ? <Ticket instrument={shown?.instrument} last={lastPrice} draft={draft} setDraft={setDraft} /> : <Assistant />}
      </aside>}
      {adding && <StudySettings study={adding} onClose={() => setAdding(null)} onSave={(params) => s.set({ studies: [...s.studies, { ...adding, params }] })} />}
    </div>
  );
}
export { studyLabel };
