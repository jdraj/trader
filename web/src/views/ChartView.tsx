import { useEffect, useMemo, useState } from "react";
import { api, usePolled } from "../api";
import PriceChart, { studyLabel, type ChartLine, type Marker } from "../charts/PriceChart";
import { price, signedPercent, toChartTime, tone } from "../format";
import { useLiveBar, useTick, type Tick } from "../live";
import { analyze, Assistant, onScreen, useAssistantBusy } from "../panels/Assistant";
import { OpenOrders, openRows, Orders, Positions } from "../panels/Orders";
import { Plans, usePlans } from "../panels/Plans";
import { Ticket, emptyDraft, type Draft } from "../panels/Ticket";
import { Watchlist } from "../panels/Watchlist";
import { CHARTS, INTERVALS, attempt, useApp } from "../store";
import type { Account, ChartData, Grid, Layout, Order, Params, Shape, ShapeKind, Study } from "../types";
import { Button, Confirm, Icon, Info, Menu, Modal, NumberInput, Segmented, Select, Switch, Tabs, TextInput } from "../ui";

function StudySettings({ study, onSave, onClose }: { study: Study; onSave: (p: Params) => void; onClose: () => void }) {
  const [p, set] = useState(study.params), item = useApp((s) => s.catalog.find((c) => c.name === study.name));
  const ok = Object.values(p).every((v) => typeof v === "string" || (v > 0 && v <= 1000));
  return <Modal title={item?.label ?? study.name} onClose={onClose} actions={<><Button onClick={onClose}>Cancel</Button><Button kind="primary" disabled={!ok} onClick={() => { onSave(p); onClose(); }}>Add to chart</Button></>}>
    <div className="grid-2">{Object.entries(p).map(([k, v]) => <label key={k} className="field"><span className="field-label">{k[0].toUpperCase() + k.slice(1)}</span>
      {k === "source" ? <Select label="Source" value={String(v)} onChange={(x) => set({ ...p, source: x })} options={["close", "open", "high", "low", "hl2", "volume"].map((x) => [x, x])} /> : <NumberInput label={k} value={v as number} min={0.1} max={1000} onChange={(x) => set({ ...p, [k]: x ?? 0 })} />}</label>)}</div>
  </Modal>;
}

const NONE: Shape[] = [];
const TOOLS: [ShapeKind, string, string][] = [
  ["level", "Price level", "Click the chart to add price levels. Drag a level to move it."], ["trend", "Trend line", "Click where the line starts, then where it ends."], ["ray", "Ray", "Click two points. The line goes on past the second one."],
  ["channel", "Channel", "Click two points for the first line, then where the second line goes."], ["box", "Box", "Click two opposite corners."], ["fib", "Fibonacci retracement", "Click where the move starts, then where it ends."],
  ["vertical", "Vertical line", "Click a bar."], ["text", "Text", "Click where the text goes. Double-click it later to change it."], ["measure", "Measure", "Click two points to see the change between them."]];
const GRIDS: [Grid, string, string][] = [["1", "One chart", "M4 5h16v14H4z"], ["2", "Two side by side", "M4 5h16v14H4zM12 5v14"], ["2r", "Two stacked", "M4 5h16v14H4zM4 12h16"], ["3", "One large, two small", "M4 5h16v14H4zM13 5v14M13 12h7"], ["4", "Four", "M4 5h16v14H4zM12 5v14M4 12h16"]];
const Drawn = ({ d }: { d: string }) => <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.6} strokeLinejoin="round" aria-hidden="true"><path d={d} /></svg>;

interface Live { shown?: ChartData; tick?: Tick; last?: number }
/** One chart with everything that belongs on it. */
function Pane({ i, many, account, list, draft, setDraft, report }: { i: number; many: boolean; account?: Account; list: Order[]; draft: Draft; setDraft: (d: Draft) => void; report: (l: Live) => void }) {
  const s = useApp(), { symbol, interval, studies } = s.cellAt(i), active = i === s.cell;
  const { data, error, reload } = usePolled<ChartData>((sig) => api("chart", "POST", { symbol, interval, indicators: studies }, sig), `${JSON.stringify([symbol, interval, studies])}`, interval === "1m" ? 15000 : 30000);
  // While new indicators load, keep showing the chart that's already there.
  const [held, setHeld] = useState<{ data: ChartData; interval: string }>();
  if (data && data !== held?.data) setHeld({ data, interval });
  const shown = data ?? (held?.data.instrument.symbol === symbol && held.interval === interval && !error ? held.data : undefined);
  const tick = useTick(symbol), bar = useLiveBar(shown, interval, tick), last = tick?.price ?? shown?.close.at(-1);
  useEffect(() => { if (active) report({ shown, tick, last }); }, [active, shown, tick, last]);
  const open = list.filter((o) => o.status === "open" && o.symbol === symbol), drawings = s.drawings[symbol] ?? NONE;
  const labels = useMemo(() => Object.fromEntries(s.catalog.map((c) => [c.name, c.label])), [s.catalog]);
  const position = account?.positions.find((p) => p.symbol === symbol);

  const protect = (role: "stop" | "target", at: number) => attempt(async () => {
    const now = (r: string) => open.find((o) => o.role === r)?.price ?? null;
    try { await api(`accounts/${account!.id}/protect`, "POST", { symbol, stop_loss: role === "stop" ? at : now("stop"), take_profit: role === "target" ? at : now("target") }); }
    finally { await s.loadAccounts(); reload(); }
    s.toast(`${role === "stop" ? "Stop loss" : "Take profit"} moved to ${price(at)}`);
  });
  const moveAlert = (id: number, at: number) => attempt(async () => {
    try { await api(`alerts/${id}`, "PUT", { symbol, spec: { kind: "price", side: at > (last ?? at) ? "above" : "below", value: at } }); } finally { await s.loadAlerts(); }
  }, `Alert moved to ${price(at)}`);
  const lines: ChartLine[] = [
    ...(position ? [{ id: "pos", price: position.avg_price, label: position.qty > 0 ? "Long" : "Short", color: "entry" as const }] : []),
    ...open.filter((o) => o.price).map((o) => ({ id: `o${o.id}`, price: o.price!, label: o.role === "stop" ? "Stop loss" : o.role === "target" ? "Take profit" : `${o.side === "buy" ? "Buy" : "Sell"} ${o.type}`, color: (o.role === "stop" ? "stop" : o.role === "target" ? "target" : "entry") as ChartLine["color"], onDrag: o.role === "stop" || o.role === "target" ? (v: number) => protect(o.role as "stop", v) : undefined })),
    ...(active ? [
      ...(draft.price && draft.type !== "market" ? [{ id: "dp", price: draft.price, label: "New order", color: "entry" as const, onDrag: (v: number) => setDraft({ ...draft, price: v }) }] : []),
      ...(draft.stop ? [{ id: "ds", price: draft.stop, label: "New stop", color: "stop" as const, onDrag: (v: number) => setDraft({ ...draft, stop: v }) }] : []),
      ...(draft.target ? [{ id: "dt", price: draft.target, label: "New target", color: "target" as const, onDrag: (v: number) => setDraft({ ...draft, target: v }) }] : [])] : []),
    ...(s.aiLevels[symbol] ?? []).map((l, n) => ({ id: `a${n}`, price: l.price, label: l.label, color: "ai" as const })),
    ...(s.alerts ?? []).flatMap((a) => (a.active && a.symbol === symbol && a.spec.kind === "price" ? [{ id: `n${a.id}`, price: a.spec.value, label: "Alert", color: "alert" as const, onDrag: (v: number) => moveAlert(a.id, v) }] : [])),
  ];
  const test = s.shownTrades?.symbol === symbol && s.shownTrades.interval === interval ? s.shownTrades : null;
  const markers = useMemo<Marker[]>(() => {
    if (test) return test.trades.flatMap((t) => { const long = t.direction === "long"; return [{ time: t.entry_time, buy: long, text: "" }, { time: t.exit_time, buy: !long, text: signedPercent(t.return_percent, 1) }]; });
    if (!shown) return [];
    return list.filter((o) => o.symbol === symbol && o.status === "filled").map((o) => ({ time: toChartTime(o.filled_at!, shown.instrument.timezone), buy: o.side === "buy", text: `${o.side === "buy" ? "Bought" : "Sold"} ${o.qty}` }));
  }, [test, list, shown?.instrument, symbol]);
  const change = moved(shown, tick, last), tool = TOOLS.find(([k]) => k === s.mode);
  return <section className={`chart-area panel ${many ? "compact" : ""} ${many && active ? "active" : ""}`} aria-label={many ? `Chart ${i + 1}, ${symbol}` : "Chart"} onPointerDownCapture={() => s.pickCell(i)} onFocusCapture={() => s.pickCell(i)}>
    {many && <header className="pane-head"><button type="button" className="link" title="Find a symbol" onClick={() => s.set({ searchOpen: "open" })}>{symbol}</button>{last !== undefined && <><b>{price(last)}</b><span className={tone(change)}>{signedPercent(change)}</span></>}<span className="grow" />
      <Select label={`Bar size of chart ${i + 1}`} value={interval} onChange={(v) => s.setCell(i, { interval: v })} options={INTERVALS} /></header>}
    {test && <div className="chart-banner">Showing {test.trades.length} backtest trades from {test.name}<Button small onClick={() => s.set({ shownTrades: null })}>Hide</Button></div>}
    {tool && active && <div className="chart-banner"><span>{tool[2]}</span><Button small onClick={() => s.set({ mode: "none" })}>Done</Button></div>}
    {shown?.close.length ? <PriceChart data={shown} live={bar} interval={interval} theme={s.theme} safeColors={s.safeColors} lines={lines} markers={markers} drawings={drawings} mode={s.mode} labels={labels}
      focusTime={test?.trades.at(-1)?.exit_time ?? null} onDraw={(d) => s.draw(symbol, d)} onBars={(n) => { onScreen[i] = n; }} onDrawn={() => s.set({ mode: "none" })} onRemoveStudy={(n) => s.setCell(i, { studies: studies.filter((_, x) => x !== n) })} />
      : error ? <div className="empty tall"><Icon name="warn" size={28} /><h3>No prices for {symbol}</h3><p>{error}</p><div className="row"><Button onClick={reload}>Try again</Button><Button onClick={() => s.setCell(i, { symbol: "DEMO:TREND" })}>Open demo prices</Button></div></div>
        : <div className="loading"><span className="spinner" /></div>}
  </section>;
}
const moved = (shown?: ChartData, tick?: Tick, last?: number) => { const n = shown?.close.length ?? 0; return tick?.change_percent ?? (n > 1 ? 100 * (last! / shown!.close[n - 2] - 1) : null); };

function Layouts({ close }: { close: () => void }) {
  const s = useApp(), [name, setName] = useState(""), [gone, setGone] = useState<Layout | null>(null), clean = name.trim();
  return <div className="layouts">
    <h4>Charts</h4><div className="grids" role="group" aria-label="How many charts">{GRIDS.map(([g, text, d]) => <button key={g} type="button" aria-label={text} title={text} aria-pressed={s.grid === g} onClick={() => s.setGrid(g)}><Drawn d={d} /></button>)}</div>
    {s.grid !== "1" && <div className="row between"><span>Same symbol in every chart</span><Switch label="Same symbol in every chart" on={s.linked} onChange={(linked) => s.set({ cells: [0, 1, 2, 3].map(s.cellAt), linked })} /></div>}
    <div className="row between"><span>Positions and orders below</span><Switch label="Positions and orders below" on={s.bottomOpen} onChange={(bottomOpen) => s.set({ bottomOpen })} /></div>
    <h4>Saved layouts <Info about="saved layouts">A layout keeps the charts, their symbols, bar sizes and indicators, and which panels are open. Drawings belong to the symbol, so you see them in every layout.</Info></h4>
    {s.layouts.length ? <ul>{s.layouts.map((l) => <li key={l.name}><button type="button" onClick={() => { s.openLayout(l); close(); }}><b>{l.name}</b><small>{[...new Set(l.cells.map((c) => c.symbol))].join(", ")}</small></button>
      <Button kind="ghost" small icon="trash" aria-label={`Delete ${l.name}`} title="Delete" onClick={() => setGone(l)} /></li>)}</ul> : <p className="muted">None yet. Arrange your charts, then save them here.</p>}
    <form className="row" onSubmit={(e) => { e.preventDefault(); if (clean) { s.saveLayout(clean); s.toast(`Saved ${clean}`); setName(""); } }}><TextInput label="Name for this layout" placeholder="Name" maxLength={40} value={name} onChange={setName} /><Button small type="submit" kind="primary" disabled={!clean}>{s.layouts.some((l) => l.name === clean) ? "Replace" : "Save"}</Button></form>
    {gone && <Confirm title={`Delete ${gone.name}?`} text="The layout goes, and your drawings stay." action="Delete" onClose={() => setGone(null)} onYes={() => s.set({ layouts: s.layouts.filter((l) => l.name !== gone.name) })} />}
  </div>;
}

export default function ChartView() {
  const s = useApp(), busy = useAssistantBusy();
  const [draft, setDraft] = useState<Draft>(emptyDraft), [bottom, setBottom] = useState<"positions" | "orders" | "history" | "plans">("positions"), [adding, setAdding] = useState<Study | null>(null), [now, setNow] = useState<Live>({});
  const { shown, tick, last } = now.shown?.instrument.symbol === s.symbol ? now : { shown: undefined, tick: undefined, last: undefined };
  const account = s.accounts.find((a) => a.id === s.accountId);
  const { data: orders = [] } = usePolled<Order[]>(() => (account ? api(`accounts/${account.id}/orders`) : Promise.resolve([])), `${account?.id}|${s.ordersTurn}`);
  const [heldOrders, setHeldOrders] = useState<{ id?: number; rows: Order[] }>({ rows: [] });
  if (orders.length && (heldOrders.rows !== orders)) setHeldOrders({ id: account?.id, rows: orders });
  const list = orders.length ? orders : heldOrders.id === account?.id && account?.stats.n ? heldOrders.rows : orders;
  const { rows: plans, reload: plansAgain } = usePlans();
  const open = list.filter((o) => o.status === "open"), change = moved(shown, tick, last);
  const drawn = (s.drawings[s.symbol]?.length ?? 0) + (s.aiLevels[s.symbol]?.length ?? 0), others = TOOLS.filter(([k]) => !["level", "trend", "measure"].includes(k)), using = others.find(([k]) => k === s.mode);
  const tool = (kind: ShapeKind) => { const [, text, how] = TOOLS.find(([k]) => k === kind)!; return <Button key={kind} kind="ghost" small icon={kind} aria-label={text} title={`${text}: ${how[0].toLowerCase()}${how.slice(1)}`} aria-pressed={s.mode === kind} onClick={() => s.set({ mode: s.mode === kind ? "none" : kind })} />; };
  return (
    <div className={`chart-view ${s.watchOpen ? "" : "no-watch"} ${s.sideOpen ? "" : "no-side"} ${s.bottomOpen ? "" : "no-bottom"}`}>
      <header className="toolbar">
        <Button kind="ghost" small icon="fold" aria-label={s.watchOpen ? "Hide watchlist" : "Show watchlist"} aria-pressed={s.watchOpen} onClick={() => s.set({ watchOpen: !s.watchOpen })} />
        <button type="button" className="symbol-button" onClick={() => s.set({ searchOpen: "open" })} title="Find a symbol (Ctrl or Cmd + K)"><Icon name="search" size={16} /><b>{s.symbol}</b><span>{shown?.instrument.name}</span></button>
        {shown && last !== undefined && <div className="last"><b>{price(last)}</b><small>{shown.instrument.currency}</small><span className={tone(change)}>{signedPercent(change)}</span>{tick && !tick.late && tick.source !== "Demo" && <span className="live-dot" title={`Live from ${tick.source}`}>Live</span>}<Info about="this price">{tick ? `${tick.source === "Demo" ? "Made up" : `Streaming from ${tick.source}`}${tick.late ? ", but this exchange sends free prices late, often by 15 minutes" : ""}. The change is since the last close.` : `${shown.instrument.source}. ${shown.instrument.delay_note} The change is against the previous bar.`}</Info></div>}
        {shown?.instrument.source === "Demo" && <span className="chip warn">Made-up prices</span>}
        {shown?.instrument.kind === "stock" && <Button small kind="ghost" icon="company" aria-label={`Company page of ${s.symbol}`} title="Company page" onClick={() => s.set({ view: "company" })} />}
        <Button small kind="ghost" icon="bell" aria-label={`Set an alert for ${s.symbol}`} title="Set an alert" onClick={() => s.set({ alerting: { symbol: s.symbol } })} />
        <span className="grow" />
        <Segmented small label="Bar size" value={s.interval} options={INTERVALS} onChange={(interval) => s.set({ interval })} />
        <Button small kind="soft" icon="spark" disabled={busy || !shown} title={busy ? "The assistant is working" : "The assistant finds the trend, levels and Fibonacci retracements, draws the ones that matter and explains them. Uses your AI key"} onClick={analyze}>Analyze</Button>
        <Menu label="Add an indicator" align="right" button={<><Icon name="indicator" size={16} /><span className="wide-only">Indicators</span></>}>{(close) => <div className="menu-list">{[true, false].map((over) => <div key={String(over)}><h4>{over ? "On the price" : "In its own pane"}</h4>{s.catalog.filter((c) => c.overlay === over).map((c) => <button key={c.name} type="button" onClick={() => { close(); if (Object.keys(c.params).length) setAdding({ name: c.name, params: { ...c.params } }); else s.set({ studies: [...s.studies, { name: c.name, params: {} }] }); }}>{c.label}</button>)}</div>)}</div>}</Menu>
        <div className="tools" role="group" aria-label="Drawing tools">
          {tool("level")}{tool("trend")}{tool("measure")}
          <Menu label="More drawing tools" align="right" button={<Icon name={using?.[0] ?? "pencil"} size={16} />}>{(close) => <div className="menu-list tool-list">{others.map(([k, text]) => <button key={k} type="button" onClick={() => { s.set({ mode: k }); close(); }}><Icon name={k} size={16} />{text}</button>)}
            {s.drawings[s.symbol]?.some((x) => x.by === "ai") && <button type="button" onClick={() => { s.draw(s.symbol, s.drawings[s.symbol].filter((x) => x.by !== "ai")); close(); }}><Icon name="trash" size={16} />Remove the assistant's drawings</button>}</div>}</Menu>
          <Button kind="ghost" small icon="trash" aria-label="Clear drawings" title={`Clear the drawings on ${s.symbol}`} disabled={!drawn} onClick={() => { s.draw(s.symbol, []); s.set({ aiLevels: { ...s.aiLevels, [s.symbol]: [] } }); }} />
        </div>
        <Menu label="Charts and layouts" align="right" button={<Drawn d={GRIDS.find(([g]) => g === s.grid)![2]} />}>{(close) => <Layouts close={close} />}</Menu>
        <Button kind={s.sideOpen ? "soft" : "primary"} small icon="spark" aria-label={s.sideOpen ? "Hide side panel" : "Trade or ask AI"} aria-pressed={s.sideOpen} onClick={() => s.set({ sideOpen: !s.sideOpen })} />
      </header>
      {s.watchOpen && <Watchlist />}
      <div className="chart-grid" data-grid={s.grid}>{Array.from({ length: CHARTS[s.grid] }, (_, i) => <Pane key={i} i={i} many={s.grid !== "1"} account={account} list={list} draft={draft} setDraft={setDraft} report={setNow} />)}</div>
      {s.bottomOpen && <section className="bottom panel" aria-label="Positions and orders">
        <Tabs label="Positions and orders" value={bottom} onChange={setBottom} options={[["positions", "Positions", account?.positions.length], ["orders", "Open orders", openRows(open).length], ["history", "History"], ["plans", "Step plans", plans.filter((p) => p.active).length]]}
          end={bottom !== "plans" && account && <Select label="Simulation account" value={String(account.id)} onChange={(v) => s.set({ accountId: +v })} options={s.accounts.map((a) => [String(a.id), `${a.name} (${a.currency})`])} />} />
        {bottom === "plans" ? <Plans rows={plans} reload={plansAgain} accounts /> : account ? bottom === "positions" ? <Positions account={account} orders={list} /> : bottom === "orders" ? <OpenOrders orders={open} /> : <Orders rows={list.filter((o) => o.status !== "open")} /> : <p className="empty">Create a simulation account to start trading.</p>}
      </section>}
      {s.sideOpen && <aside className="side-panel panel" aria-label="Trade and assistant">
        <Tabs label="Side panel" value={s.side} onChange={(side) => s.set({ side })} options={[["assistant", "Assistant"], ["order", "Place order"]]} />
        {s.side === "order" ? <Ticket instrument={shown?.instrument} last={last} draft={draft} setDraft={setDraft} /> : <Assistant />}
      </aside>}
      {adding && <StudySettings study={adding} onClose={() => setAdding(null)} onSave={(params) => s.set({ studies: [...s.studies, { ...adding, params }] })} />}
    </div>
  );
}
export { studyLabel };
