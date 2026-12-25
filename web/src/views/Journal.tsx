import { useMemo, useRef, useState } from "react";
import { api, usePolled } from "../api";
import { palette } from "../charts/theme";
import { TimeChart } from "../charts/viz";
import { money, percent, price, qty, signedMoney, signedPercent, tone, when } from "../format";
import { named, parseOption } from "../options";
import { attempt, useApp } from "../store";
import type { Journal as Data, JournalBy, JournalGroup, JournalKind, JournalTrade } from "../types";
import { Button, Confirm, Field, Info, Modal, Note, Segmented, Select, Table, Tabs, TextInput } from "../ui";

const KINDS: [JournalKind, string][] = [["real", "Real money"], ["paper", "Moomoo paper"], ["sim", "Simulation"]];
const BY: [JournalBy, string][] = [["setup", "Setup"], ["market", "Market"], ["time", "Time of day"], ["weekday", "Weekday"], ["held", "How long you held"], ["symbol", "Symbol"], ["direction", "Direction"]];
const trades = (n: number) => `${n} ${n === 1 ? "trade" : "trades"}`;
const date = (t: number) => new Date(t * 1000).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });

/** One bar per group, from the middle: right made money, left lost it. */
function GroupBars({ groups, currency, few }: { groups: JournalGroup[]; currency: string; few: number }) {
  const [all, setAll] = useState(false), max = Math.max(...groups.map((g) => Math.abs(g.total)), 0.01);
  const shown = all || groups.length <= 12 ? groups : [...groups.slice(0, 6), ...groups.slice(-6)];
  return <><ul className="group-bars">{shown.map((g) => (
    <li key={g.name} title={`Average ${signedMoney(g.average!, currency)} a trade. Best ${signedMoney(g.best!)}, worst ${signedMoney(g.worst!)}`}><span>{parseOption(g.name) ? named(g.name) : g.name}</span>
      <div className="group-bar"><i className={`${g.total >= 0 ? "up" : "down"} ${g.few ? "few" : ""}`} style={{ width: `${(50 * Math.abs(g.total)) / max}%` }} /></div>
      <span className={tone(g.total)}>{signedMoney(g.total)}</span><small>{trades(g.trades)}, {percent(g.win_rate, 0)} won{g.few ? ", too few to judge" : ""}</small></li>))}</ul>
    <div className="row wrap between pad-x"><span className="muted small">Total in {currency}, after fees. Faded bars have fewer than {few} trades.</span>{shown.length < groups.length && <Button small onClick={() => setAll(true)}>Show all {groups.length}</Button>}</div></>;
}

function ImportDialog({ start, onClose, onDone }: { start: "real" | "paper"; onClose: () => void; onDone: (where: "real" | "paper") => void }) {
  const s = useApp(), [where, setWhere] = useState(start), [file, setFile] = useState<File | null>(null), [busy, setBusy] = useState(false), [problem, setProblem] = useState(""), [undo, setUndo] = useState(false), pick = useRef<HTMLInputElement>(null);
  const send = async () => {
    setBusy(true); setProblem("");
    try {
      const bytes = new Uint8Array(await file!.arrayBuffer()), kind = bytes[0] === 0xff && bytes[1] === 0xfe ? "utf-16le" : bytes[0] === 0xfe && bytes[1] === 0xff ? "utf-16be" : "utf-8";
      const r = await api<{ orders: number; new: number; known: number; unreadable: number; unsupported: number }>("journal/import", "POST", { where, text: new TextDecoder(kind).decode(bytes) });
      const left = [r.known && `${r.known} were already here`, r.unreadable && `${r.unreadable} couldn't be read`, r.unsupported && `${r.unsupported} are in markets Trader doesn't cover`].filter(Boolean).join(", ");
      s.toast(`${r.new} orders added${left ? `. ${left}` : ""}`, !!(r.unreadable || r.unsupported));
      onDone(where); onClose();
    } catch (e) { setProblem((e as Error).message); }
    setBusy(false);
  };
  return <><Modal title="Import a Moomoo file" onClose={onClose} actions={<><Button onClick={onClose}>Cancel</Button><Button kind="primary" disabled={!file} busy={busy} onClick={send}>Import</Button></>}>
    <p>In Moomoo's desktop app, open your account's order history and export it as CSV. The file stays on this computer.</p>
    <Segmented label="Kind of account" value={where} onChange={setWhere} options={[["real", "Real money"], ["paper", "Moomoo paper"]]} />
    <input ref={pick} type="file" accept=".csv,.txt,text/csv" hidden aria-label="File" onChange={(e) => { setFile(e.target.files?.[0] ?? null); setProblem(""); }} />
    <div className="row wrap"><Button onClick={() => pick.current?.click()}>Choose file</Button><span className="muted">{file?.name ?? "No file chosen"}</span></div>
    {problem && <div role="alert"><Note kind="bad">{problem}</Note></div>}
    <p className="muted">You can import again later, or read the same orders from Moomoo. Trader recognises orders it already has. <button type="button" className="link" onClick={() => setUndo(true)}>Remove imported orders</button></p>
  </Modal>{undo && <Confirm title="Remove imported orders?" action="Remove" text={`This removes ${where === "real" ? "real-money" : "paper"} orders that only came from files, with your notes on them. Orders read from Moomoo stay.`} onClose={() => setUndo(false)}
    onYes={() => attempt(async () => { const r = await api<{ removed: number }>(`journal/import?where=${where}`, "DELETE"); s.toast(`${r.removed} orders removed`); onDone(where); onClose(); })} />}</>;
}

function TradeNote({ trade: t, setups, onClose, onDone }: { trade: JournalTrade; setups: string[]; onClose: () => void; onDone: () => void }) {
  const [setup, setSetup] = useState(t.setup ?? ""), [note, setNote] = useState(t.note), [busy, setBusy] = useState(false);
  const save = async () => { setBusy(true); const r = await attempt(() => api("journal/note", "PUT", { key: t.key, setup, note }), "Saved"); setBusy(false); if (r) { onDone(); onClose(); } };
  return <Modal title={`${named(t.symbol)}, ${date(t.closed)}`} onClose={onClose} actions={<><Button onClick={onClose}>Cancel</Button><Button kind="primary" busy={busy} onClick={save}>Save</Button></>}>
    <Field label="Setup" info="Your reason for entering, such as Breakout or Earnings. Use the same words each time, so the journal can compare them."><TextInput label="Setup" value={setup} onChange={setSetup} maxLength={60} placeholder="Breakout" /></Field>
    {!!setups.length && <div className="baskets">{setups.slice(0, 12).map((x) => <button key={x} type="button" className="chip" aria-pressed={x === setup} onClick={() => setSetup(x)}>{x}</button>)}</div>}
    <Field label="Note"><textarea aria-label="Note" value={note} maxLength={2000} onChange={(e) => setNote(e.target.value)} placeholder="What went well, and what would you do differently?" /></Field>
  </Modal>;
}

export default function Journal() {
  const s = useApp(), [where, setWhere] = useState<JournalKind>(), [days, setDays] = useState(""), [by, setBy] = useState<JournalBy>("setup"), [importing, setImporting] = useState(false), [editing, setEditing] = useState<JournalTrade | null>(null);
  const query = new URLSearchParams({ ...(where && { where }), ...(days && { days }) }).toString();
  const { data, error, reload } = usePolled<Data>(() => api(`journal?${query}`), `journal|${query}`, 10000);
  const kept = useRef<Data>(undefined); // keeps the page in place while another period loads
  if (data) kept.current = data;
  const d = data ?? kept.current;
  const lines = useMemo(() => { const p = palette(false), shift = -new Date().getTimezoneOffset() * 60; return d?.line.length ? [{ name: "Result so far", color: p.series[0], points: [{ time: d.trades.at(-1)!.opened + shift, value: 0 }, ...d.line.map((x) => ({ time: x.time + shift, value: x.value }))].sort((a, b) => a.time - b.time) }] : []; }, [d?.line.length, d?.summary.total, d?.where, s.theme]);
  if (!d) return error ? <div className="page"><h1>Journal</h1><Note kind="bad">{error}</Note></div> : <div className="loading"><span className="spinner" /></div>;
  const m = d.summary, c = d.currency, kind = where ?? d.where, live = kind !== "sim";
  const sync = () => attempt(async () => { await api("journal/sync", "POST"); reload(); });
  const read = <Button icon="download" busy={d.sync.running} onClick={sync}>{d.sync.running ? "Reading Moomoo" : d.sync.auto ? "Update from Moomoo" : "Get my trades from Moomoo"}</Button>;
  return <div className="page"><header className="page-head"><h1>Journal</h1>
    <Segmented label="Kind of account" value={kind} onChange={setWhere} options={KINDS} />
    <Select label="Period" value={days} onChange={setDays} options={[["", "All time"], ["30", "Last 30 days"], ["90", "Last 90 days"], ["365", "Last year"]]} /><span className="grow" />
    {live && <>{d.sync.on && read}<Button onClick={() => setImporting(true)}>Import a file</Button></>}</header>
    {error && <Note kind="bad">{error}</Note>}{live && d.sync.error && <Note>Trader couldn't read your orders from Moomoo. {d.sync.error}</Note>}
    {!m.trades ? <div className="panel empty tall"><h3>{d.sync.running && live ? "Reading your orders" : d.open.length ? "No finished trades yet" : "Nothing here yet"}</h3>
      <p>{d.sync.running && live ? "The first time can take a minute, because Moomoo limits how fast apps may ask." : d.counts[kind] && days ? "No trade ended in this period. Choose a longer one." : live ? `The journal shows which setups, markets and times of day make or lose you money. ${d.sync.on ? "Trader can read your past orders from Moomoo, or from a file you exported there." : "Import the order history you exported from Moomoo, or connect Moomoo in Settings."}` : "Close a position in a simulation account and it shows up here."}</p></div> : <>
      <div className="stats">{([["Result after fees", <span className={tone(m.total)}>{signedMoney(m.total, c)}</span>], ["Finished trades", m.trades], ["Won", percent(m.win_rate, 0)], ["Average win", m.average_win === null ? "None yet" : signedMoney(m.average_win, c)], ["Average loss", m.average_loss === null ? "None yet" : signedMoney(m.average_loss, c)],
        ["Won for each 1 lost", m.profit_factor === null ? "No losses" : m.profit_factor.toFixed(2)]] as const).map(([k, v]) => <div className="stat" key={k}><span>{k}{k === "Won for each 1 lost" && <> <Info about={k}>All winning trades added up, divided by all losing ones. Above 1 means you made money.</Info></>}</span><b>{v}</b></div>)}</div>
      <div className="journal-top"><section className="panel pad"><h2>Result over time</h2><TimeChart lines={lines} theme={s.theme} height={220} format={(v) => money(v)} label="Result of finished trades over time" /></section>
        <section className="panel pad standouts"><h2>What stands out <Info about="what stands out">Groups of at least {d.few} trades that did better or worse than your other trades by more than luck easily explains. With many groups to compare, one can still get here by chance.</Info></h2>
          {d.standouts.length ? <ul>{d.standouts.slice(0, 8).map((g) => <li key={g.by + g.name}><span><b>{g.name}</b> {g.average! > g.others! ? "did better" : "did worse"} than the rest <small className="muted">({trades(g.trades)}, {percent(g.win_rate, 0)} won)</small></span><span className="nowrap"><b className={tone(g.average)}>{signedMoney(g.average!, c)}</b> a trade, others {signedMoney(g.others!)}</span></li>)}</ul>
            : <p className="muted">Nothing yet. {m.trades < 30 ? `With ${trades(m.trades)}, most differences are still luck.` : "The differences between your groups could all be luck."} Naming the setup of each trade helps to find what works.</p>}</section></div>
      <section className="panel"><Tabs label="Group by" value={by} onChange={setBy} options={BY} /><GroupBars key={by} groups={d.breakdown[by] ?? []} currency={c} few={d.few} />
        {by === "time" && <p className="muted small pad-x">When you entered, in the exchange's own time.</p>}</section>
      <section className="panel"><h2 className="pad-title">Finished trades</h2><Table label="Finished trades" rows={d.trades} id={(t) => t.key} start={["closed", -1]} empty="No finished trades." columns={[
        { key: "closed", title: "Closed", cell: (t) => <span title={when(t.closed)}>{date(t.closed)}</span>, sort: (t) => t.closed }, { key: "symbol", title: "Symbol", sort: (t) => t.symbol, cell: (t) => parseOption(t.symbol) ? named(t.symbol) : <button type="button" className="link" title={t.name} onClick={() => s.set({ symbol: t.symbol, view: "chart" })}>{t.symbol}</button> },
        { key: "qty", title: "Quantity", num: true, cell: (t) => `${qty(t.qty)}${t.direction === "short" ? " short" : ""}` }, { key: "entry", title: "In", num: true, cell: (t) => price(t.entry) }, { key: "exit", title: "Out", num: true, cell: (t) => t.ended ? <span title="It ran out. Its worth comes from the share's price that day.">{price(t.exit) || "0.00"}, ran out</span> : price(t.exit) },
        { key: "fees", title: "Fees", num: true, cell: (t) => money(t.fees) }, { key: "net", title: "Result", num: true, sort: (t) => t.net, cell: (t) => <span className={tone(t.own)}>{signedMoney(t.own, d.converted ? t.currency : "")}</span> }, { key: "ret", title: "Return", num: true, sort: (t) => t.return_percent ?? 0, cell: (t) => <span className={tone(t.return_percent)}>{signedPercent(t.return_percent, 1)}</span> },
        ...(d.trades.some((t) => t.times_risk !== null) ? [{ key: "risk", title: "Against risk", num: true, sort: (t: JournalTrade) => t.times_risk ?? 0, cell: (t: JournalTrade) => t.times_risk === null ? "" : <span title="The result divided by what the stop loss put at risk">{t.times_risk > 0 ? "+" : ""}{t.times_risk.toFixed(1).replace("-", "−")}×</span> }] : []),
        { key: "setup", title: "Setup", sort: (t) => t.setup ?? "", cell: (t) => t.setup ?? <span className="muted">Not noted</span> }, { key: "note", title: "Note", cell: (t) => <span className="journal-note" title={t.note}>{t.note}</span> }, { key: "act", title: "", cell: (t) => <Button small aria-label={`Note on ${t.symbol}, ${when(t.closed)}`} onClick={() => setEditing(t)}>Edit</Button> }]} /></section></>}
    {!!d.missing.length && <Note>Left out: sales without a buy on record, for {d.missing.slice(0, 6).map((x) => `${qty(x.qty)} ${x.symbol}`).join(", ")}{d.missing.length > 6 ? ` and ${d.missing.length - 6} more` : ""}. Import an older file to fill in the buys. A share split can cause this too.</Note>}
    {(!!m.trades || !!d.open.length) && <p className="muted small">{d.open.length > 0 && `${trades(d.open.length)} still open and not counted. `}Buying and selling in parts counts as one trade, which ends when nothing is left. {d.converted && "Totals are in ringgit at the rate of the day each trade ended. "}{d.no_fees > 0 && `Fees are missing for ${d.no_fees} orders, so results look slightly too good. `}{live && d.sync.last && `Last read from Moomoo ${when(d.sync.last)}.`}</p>}
    {importing && <ImportDialog start={kind === "paper" ? "paper" : "real"} onClose={() => setImporting(false)} onDone={(w) => { setWhere(w); setDays(""); reload(); }} />}
    {editing && <TradeNote trade={editing} setups={d.setups} onClose={() => setEditing(null)} onDone={reload} />}
  </div>;
}
