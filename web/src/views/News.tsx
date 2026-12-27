import { useMemo, useState } from "react";
import { api, usePolled } from "../api";
import { compact, money, percent, price, qty, signedPercent, tone, when } from "../format";
import { Assistant, ask, useAssistantBusy } from "../panels/Assistant";
import { attempt, useApp } from "../store";
import type { FilingsSetup, Fund, FundMove, Highlight, Idea, IdeaList, Insiders, NoteGroup, NoteList, NoteView, Odds, Review, Source, Story } from "../types";
import { Button, Confirm, Field, Icon, Info, Modal, Note, NumberInput, Segmented, Select, Switch, Table, Tabs, TextInput } from "../ui";

const KINDS: [string, string][] = [["", "All news"], ["company", "Your watchlist"], ["markets", "Markets"], ["world", "World and politics"], ["science", "Science and tech"], ["official", "Official"], ["forum", "Forums"]];
const day = (iso: string) => new Date(`${iso}T00:00:00Z`).toLocaleDateString("en-GB", { timeZone: "UTC", day: "numeric", month: "short", year: "numeric" });
const Out = ({ href, children }: { href: string; children: React.ReactNode }) => <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>;
const openChart = (symbol: string) => useApp.getState().set({ symbol, interval: "1d", view: "chart" });

// ---- Highlights ----

const OUTCOME: Record<Highlight["state"], string> = { listed: "", studying: "Being studied now.", idea: "Trade idea:", note: "Noted, no trade:", passed: "Studied, nothing to do:", limit: "Not studied, because the daily limit was reached.", problem: "The study didn't work:" };
function HighlightRow({ h }: { h: Highlight }) {
  const s = useApp();
  return <li><div className="note-head"><h3>{h.title}</h3>{h.symbols.map((x) => <button key={x} type="button" className="chip pick" title={`Open the ${x} chart`} onClick={() => openChart(x)}>{x}</button>)}</div>
    <p>{h.why}</p>
    {h.state !== "listed" && <div className={`outcome ${h.state === "idea" ? "made" : ""}`}><p>{h.state === "studying" && <span className="spinner" />}<b>{OUTCOME[h.state]}</b> {h.detail}</p>{h.idea_id && <Button small onClick={() => s.set({ newsTab: "ideas" })}>See the idea</Button>}</div>}
    <p className="sources-line">{h.evidence.map((e, n) => <span key={n}><Out href={e.url!}>{e.title}</Out> <small>{e.publisher}</small></span>)}</p></li>;
}
let reviewing = false; // kept while you look at another tab
function Highlights() {
  const s = useApp(), [busy, setBusy] = useState(reviewing), [limit, setLimit] = useState<number | null>(null), [editing, setEditing] = useState(false);
  const { data, error, reload } = usePolled<Review>(() => api("review"), "review", 5000);
  const [held, setHeld] = useState<Review>();
  if (data && data !== held) setHeld(data);
  const r = data ?? held, ai = s.ai.find((a) => a.stored_in);
  const groups = useMemo(() => { const m = new Map<number, Highlight[]>(); r?.items.forEach((h) => m.set(h.review, [...(m.get(h.review) ?? []), h])); return [...m]; }, [r]);
  const review = async () => {
    reviewing = true; setBusy(true);
    await attempt(async () => { const x = await api<{ highlights: number; ideas: number; notes: number }>("review", "POST", { provider: ai!.id }), n = (k: number, one: string) => `${k} ${one}${k === 1 ? "" : "s"}`;
      s.toast(x.highlights ? `${n(x.highlights, "highlight")}, ${n(x.ideas, "trade idea")}, ${n(x.notes, "note")}` : "Nothing new worth highlighting"); });
    reviewing = false; setBusy(false); reload(); useApp.setState((x) => ({ notesTurn: x.notesTurn + 1, ideasTurn: x.ideasTurn + 1 }));
  };
  const saveLimit = () => limit && attempt(async () => { await api("review/limit", "PUT", { dollars: limit }); setEditing(false); reload(); }, "Daily limit saved");
  return <>
    <section className="panel pad finder"><div><h2>The news that matters</h2><p className="muted">A cheap model reads every new headline and picks a few. A stronger one studies the best one to three, and saves a trade idea or a note. Ideas never become orders by themselves.{r?.reviewed && ` Last reviewed ${when(r.reviewed)}.`}</p></div>
      <div className="row wrap"><Select label="Review the news automatically" value={String(r?.hours ?? 0)} onChange={(h) => ai ? attempt(async () => { await api("review/auto", "PUT", { hours: Number(h), provider: ai.id }); reload(); }) : s.toast("Add an AI key in Settings first.", true)} options={[["0", "Only when I ask"], ["1", "Every hour"], ["3", "Every 3 hours"], ["6", "Every 6 hours"]]} />
        <Info about="automatic reviews">Works while Trader is running, and tells you with a notification when there are highlights. Reviewing more often finds news sooner and can cost more, up to your daily limit.</Info>
        {ai ? <Button kind="primary" icon="spark" busy={busy || r?.running} onClick={review}>Review now</Button> : <Button kind="primary" onClick={() => s.set({ view: "settings" })}>Add an AI key</Button>}</div>
      {r && <div className="budget">{editing ? <form className="row wrap" onSubmit={(e) => { e.preventDefault(); saveLimit(); }}><span className="muted">Daily limit for news and trade reviews</span><NumberInput label="Daily limit in US dollars" value={limit} min={0.05} max={100} unit="USD" onChange={setLimit} /><Button small type="submit" kind="primary" disabled={!limit}>Save</Button><Button small onClick={() => setEditing(false)}>Cancel</Button></form>
        : <><span className="muted">Spent today: <b>{money(r.spent, "USD", r.spent && r.spent < 0.1 ? 3 : 2)}</b> of {money(r.limit, "USD")} <Info about="the daily limit">Trader works this out from the tokens used and list prices, and stops before a request that could go over. Your provider's own bill is what counts. Questions you ask the assistant aren't included.</Info></span><div className="meter"><span style={{ width: `${Math.min(100, (100 * r.spent) / r.limit)}%` }} /></div><Button small kind="ghost" onClick={() => { setLimit(r.limit); setEditing(true); }}>Change limit</Button></>}</div>}</section>
    {error && !r && <Note kind="bad">{error}</Note>}{r?.error && <Note>The last automatic review didn't work: {r.error}</Note>}
    {r?.left_out && <Note>{r.left_out.by}'s content filter refused some headlines in the last review, so {r.left_out.count} of {r.left_out.of} were left out. It can react to ordinary news about politics or conflict.</Note>}
    {groups.map(([at, items]) => <section key={at}><h3 className="day">{when(at)}</h3><ul className="panel notes">{items.map((h) => <HighlightRow key={h.id} h={h} />)}</ul></section>)}
    {r && !r.items.length && <div className="empty tall"><Icon name="news" size={28} /><h3>No highlights yet</h3><p>Review the news to start, or let Trader do it every few hours. News is often in the price within minutes, so expect more notes than trade ideas.</p></div>}
  </>;
}

// ---- Ideas ----

const FOCUS = {
  all: "anywhere: stocks, funds, currencies or crypto",
  watch: "among the symbols on my watchlist (look at news of kind company first)",
  bursa: "among companies listed on Bursa Malaysia. World and US news counts when it affects them",
};
const findIdeas = (focus: keyof typeof FOCUS) => ask(`Find trade ideas ${FOCUS[focus]}. Go through the last two days of news, politics, science and official announcements, then the betting odds. Check prices before you settle on anything. Save at most three ideas you would defend, then tell me briefly what you found and what you ruled out.`, true);

/** Where the price is now between the stop and the target. */
function IdeaTrack({ idea: i }: { idea: Idea }) {
  const now = i.last ?? i.price, all = [i.stop, i.target, i.price, now], lo = Math.min(...all), span = Math.max(...all) - lo || 1;
  const x = (p: number) => ((p - lo) / span) * 100, band = (a: number, b: number) => ({ left: `${Math.min(x(a), x(b))}%`, width: `${Math.abs(x(a) - x(b))}%` });
  const labels = ([["Stop loss", i.stop], ["Suggested at", i.price], [i.ended ? "Closed at" : "Now", now], ["Target", i.target]] as [string, number][]).sort((a, b) => a[1] - b[1]);
  return (
    <div className="idea-track" role="img" aria-label={`Stop ${price(i.stop)}, suggested at ${price(i.price)}, target ${price(i.target)}, now ${price(now)}`}>
      <div className="rail"><span className="down" style={band(i.stop, i.price)} /><span className="up" style={band(i.price, i.target)} /><em style={{ left: `${x(i.price)}%` }} /><b style={{ left: `${x(now)}%` }} /></div>
<dl>{labels.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{price(v)}</dd></div>)}</dl>
    </div>
  );
}
function IdeaCard({ idea: i, onDelete }: { idea: Idea; onDelete: () => void }) {
  const s = useApp();
  const show = () => { s.set({ aiLevels: { ...s.aiLevels, [i.symbol]: [{ price: i.stop, label: "Idea stop" }, { price: i.target, label: "Idea target" }] } }); openChart(i.symbol); };
  const order = () => { s.set({ pendingOrder: { symbol: i.symbol, side: i.direction === "long" ? "buy" : "sell", stop: i.stop, target: i.target }, side: "order", sideOpen: true }); openChart(i.symbol); };
  return (
    <article className="panel pad idea">
      <header><div><h3>{i.title}</h3><p className="muted"><b>{i.symbol}</b> {i.name}</p></div>
        <div className="idea-result"><strong className={tone(i.result)}>{signedPercent(i.result, 1)}</strong><small>{i.status === "target" ? "Reached target" : i.status === "stopped" ? "Hit stop loss" : "So far"}</small></div></header>
      <div className="row wrap"><span className="chip">{i.direction === "long" ? "Buy" : "Sell short"}</span><span className="chip">Over {i.horizon}</span><span className={`chip ${i.strength === "weak" ? "warn" : ""}`}>{i.strength === "strong" ? "Strong" : i.strength === "fair" ? "Fair" : "Weak"} evidence</span>{i.origin === "news" && <span className="chip">News review</span>}<span className="muted small">{when(i.created)}{i.market !== null && `, US market ${signedPercent(i.market, 1)} since`}</span></div>
      {i.error ? <Note>{i.error}</Note> : <IdeaTrack idea={i} />}
      {i.since_news && <p className="small muted">When this was saved: {i.since_news}</p>}
      <p>{i.thesis}</p><p><b>Wrong if:</b> {i.risk}</p>
      <details className="fold"><summary>Evidence<span>{i.evidence.length}</span></summary><ul className="evidence">{i.evidence.map((e, n) => <li key={n}>{e.url ? <><Out href={e.url}>{e.title}</Out> <small>{e.publisher}</small></> : e.title}</li>)}</ul></details>
      <footer className="row wrap"><Button small icon="chart" onClick={show}>Show on chart</Button>{i.status === "open" && <Button small onClick={order}>Prepare simulated order</Button>}<Button small kind="ghost" icon="trash" aria-label={`Delete idea: ${i.title}`} onClick={onDelete} /></footer>
    </article>
  );
}
function Ideas() {
  const [from, setFrom] = useState<"all" | "news">("all");
  const s = useApp(), busy = useAssistantBusy(), [focus, setFocus] = useState<keyof typeof FOCUS>("all"), [del, setDel] = useState<Idea | null>(null);
  const { data, error, reload } = usePolled<IdeaList>(() => api("ideas"), `ideas|${s.ideasTurn}`, 60000);
  const [held, setHeld] = useState<IdeaList>();
  if (data && data !== held) setHeld(data);
  const list = data ?? held, mixed = !!list?.news_record.count && list.news_record.count < list.record.count, only = mixed && from === "news", r = only ? list?.news_record : list?.record, ready = s.ai.some((a) => a.stored_in);
  return <>
    <section className="panel pad finder"><div><h2>Find ideas in today's news</h2><p className="muted">The assistant reads the headlines, odds and prices, then saves the ideas it would defend. This uses your AI key.</p></div>
      <div className="row wrap"><Segmented small label="Where to look" value={focus} onChange={setFocus} options={[["all", "Everywhere"], ["watch", "My watchlist"], ["bursa", "Bursa Malaysia"]]} />
        {ready ? <Button kind="primary" icon="spark" busy={busy} onClick={() => findIdeas(focus)}>Find ideas</Button> : <Button kind="primary" onClick={() => s.set({ view: "settings" })}>Add an AI key</Button>}</div></section>
    {error && !list && <Note kind="bad">{error}</Note>}
    {mixed && <div className="row wrap"><Segmented small label="Which ideas" value={from} onChange={setFrom} options={[["all", "All ideas"], ["news", "From news reviews"]]} /></div>}
    {!!r?.count && <div className="stats"><div className="stat"><span>Ideas so far</span><b>{r.count}</b><small>{r.open} still open</small></div>
      <div className="stat"><span>Reached target</span><b>{r.target}</b><small>{r.stopped} hit the stop loss</small></div>
      <div className="stat"><span>Average result</span><b className={tone(r.average)}>{signedPercent(r.average, 1)}</b><small>Before fees</small></div>
      <div className="stat"><span>Against the US market <Info about="this comparison">How much better or worse the average idea did than the S&P 500 fund SPY over the same days. Around 20 finished ideas is the least that starts to mean anything.</Info></span><b className={tone(r.against_market)}>{signedPercent(r.against_market, 1)}</b><small>Percentage points</small></div></div>}
    {list?.ideas.filter((i) => !only || i.origin === "news").map((i) => <IdeaCard key={i.id} idea={i} onDelete={() => setDel(i)} />)}
    {list && !list.ideas.length && <div className="empty tall"><Icon name="news" size={28} /><h3>No ideas yet</h3><p>Choose Find ideas above, or press Save ideas and notes under any reply from the assistant. Each idea shows its evidence, a stop loss and a target. The app then tracks how it turns out, so you can see whether the ideas are any good before trusting them.</p></div>}
    {del && <Confirm title="Delete this idea?" text="Its result will no longer count in the record above." action="Delete idea" onClose={() => setDel(null)} onYes={() => attempt(async () => { await api(`ideas/${del.id}`, "DELETE"); reload(); }, "Idea deleted")} />}
  </>;
}

// ---- Notes ----

const VIEW: Record<NoteView, [string, string, string]> = { good: ["Looks good", "Good to consider", "check"], avoid: ["Better avoided", "Better avoided", "close"], watch: ["Watch", "Worth watching", "history"] };
const ViewChip = ({ view }: { view: NoteView }) => <span className={`verdict ${view}`}><Icon name={VIEW[view][2]} size={13} />{VIEW[view][0]}</span>;
function NoteRow({ g, reload }: { g: NoteGroup; reload: () => void }) {
  const [n, ...older] = g.notes;
  const remove = (id: number) => attempt(async () => { await api(`notes/${id}`, "DELETE"); reload(); }, "Note deleted");
  const Evidence = ({ of }: { of: typeof n }) => <p className="sources-line">{of.evidence.map((e, x) => <span key={x}>{e.url ? <><Out href={e.url}>{e.title}</Out> <small>{e.publisher}</small></> : e.title}</span>)}</p>;
  return <li><div className="note-head"><ViewChip view={g.view} /><h3>{g.name}</h3>{g.symbol && <button type="button" className="chip pick" title={`Open the ${g.symbol} chart`} onClick={() => openChart(g.symbol!)}>{g.symbol}</button>}<span className="grow" />
    {g.change !== null && <span className="small"><span className="muted">Since then </span><b className={tone(Number(g.change.toFixed(1)))}>{signedPercent(g.change, 1)}</b></span>}
    <Button small kind="ghost" icon="trash" aria-label={`Delete note on ${g.name}`} onClick={() => remove(n.id)} /></div>
    <p>{n.reason}</p><Evidence of={n} /><small className="muted">{when(n.created)}</small>
    {!!older.length && <details className="fold"><summary>Earlier notes<span>{older.length}</span></summary><ol className="note-history">{older.map((o) => <li key={o.id}><div className="note-head"><ViewChip view={o.view} /><small className="muted">{when(o.created)}</small><span className="grow" /><Button small kind="ghost" icon="trash" aria-label={`Delete note from ${when(o.created)}`} onClick={() => remove(o.id)} /></div><p>{o.reason}</p><Evidence of={o} /></li>)}</ol></details>}</li>;
}
function Notes() {
  const s = useApp(), [view, setView] = useState<NoteView | "all">("all");
  const { data, error, reload } = usePolled<NoteList>(() => api("notes"), `notes|${s.notesTurn}`, 60000);
  const [held, setHeld] = useState<NoteList>();
  if (data && data !== held) setHeld(data);
  const list = data ?? held, count = (v: NoteView) => list?.items.filter((i) => i.view === v).length ?? 0;
  return <>
    <p className="muted">What the news means for each investment. The news review adds these, and so does the assistant.</p>
    {error && !list && <Note kind="bad">{error}</Note>}
    {!!list?.items.length && <><div className="stats">{(["good", "avoid", "watch"] as const).map((v) => <div className="stat" key={v}><span>{VIEW[v][1]}</span><b>{count(v)}</b><small>{list.averages[v] === null ? "No prices yet" : <>Average move since: <span className={tone(Number(list.averages[v]?.toFixed(1)))}>{signedPercent(list.averages[v], 1)}</span></>}</small></div>)}</div>
      <div className="row wrap"><Segmented small label="Show notes" value={view} onChange={setView} options={[["all", "All"], ["good", "Good"], ["avoid", "Avoid"], ["watch", "Watch"]]} /></div>
      <ul className="panel notes">{list.items.filter((i) => view === "all" || i.view === view).map((g) => <NoteRow key={g.key} g={g} reload={reload} />)}</ul></>}
    {list && !list.items.length && <div className="empty tall"><Icon name="news" size={28} /><h3>No notes yet</h3><p>Review the news under Highlights to start. Each note links to its stories, and shows how the price moved afterwards so you can judge whether it was right.</p></div>}
  </>;
}

// ---- News ----

function Sources({ onClose }: { onClose: () => void }) {
  const { data, reload } = usePolled<Source[]>(() => api("news/sources"), "sources");
  const [url, setUrl] = useState(""), [name, setName] = useState(""), [kind, setKind] = useState("markets"), [busy, setBusy] = useState(false);
  const add = async () => { setBusy(true); const ok = await attempt(() => api("news/sources", "POST", { url, name, kind }), "Feed added"); setBusy(false); if (ok) { setUrl(""); setName(""); reload(); } };
  return <Modal title="News sources" wide onClose={onClose}>
    <ul className="sources">{data?.map((x) => <li key={x.id}><div><b>{x.name}</b><small>{KINDS.find(([k]) => k === x.kind)?.[1]}{x.error && x.on && <span className="error">. {x.error}</span>}</small></div>
      {x.custom && <Button small kind="ghost" icon="trash" aria-label={`Remove ${x.name}`} onClick={() => attempt(async () => { await api(`news/sources/${x.id}`, "DELETE"); reload(); })} />}
      <Switch label={x.name} on={x.on} onChange={(on) => attempt(async () => { await api(`news/sources/${x.id}`, "PUT", { on }); reload(); })} /></li>)}</ul>
    <form className="add-feed" onSubmit={(e) => { e.preventDefault(); add(); }}><h3>Add a feed <Info about="feeds">Most news sites, blogs and forums offer an RSS address. Look for "RSS" on the site.</Info></h3>
      <Field label="RSS address"><TextInput label="RSS address" value={url} onChange={setUrl} placeholder="https://example.com/feed.xml" /></Field>
      <div className="grid-2"><Field label="Name"><TextInput label="Name" value={name} onChange={setName} maxLength={60} /></Field><Field label="Kind"><Select wide label="Kind" value={kind} onChange={setKind} options={KINDS.slice(2)} /></Field></div>
      <Button type="submit" kind="primary" busy={busy} disabled={!/^https?:\/\/.+\..+/.test(url.trim())}>Add feed</Button></form>
  </Modal>;
}
function Feed() {
  const [kind, setKind] = useState(""), [text, setText] = useState(""), [symbol, setSymbol] = useState(""), [manage, setManage] = useState(false), [busy, setBusy] = useState(false);
  const { data, error, reload } = usePolled<{ items: Story[]; loading: boolean; updated: number | null }>((sig) => api(`news?${new URLSearchParams({ q: text, kind, symbol })}`, "GET", undefined, sig), `${kind}|${text}|${symbol}`, 20000);
  const [held, setHeld] = useState(data);
  if (data && data !== held) setHeld(data);
  const shown = data ?? held;
  const counts = useMemo(() => { const m = new Map<string, number>(); shown?.items.forEach((n) => n.symbols.forEach((x) => m.set(x, (m.get(x) ?? 0) + 1))); return [...m].sort((a, b) => b[1] - a[1]).slice(0, 10); }, [shown]);
  const groups = useMemo(() => { const m = new Map<string, Story[]>(); shown?.items.forEach((n) => { const d = new Date(n.published * 1000).toDateString(), k = d === new Date().toDateString() ? "Today" : d === new Date(Date.now() - 864e5).toDateString() ? "Yesterday" : new Date(n.published * 1000).toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" }); m.set(k, [...(m.get(k) ?? []), n]); }); return [...m]; }, [shown]);
  const refresh = async () => { setBusy(true); await attempt(() => api("news/refresh", "POST")); setBusy(false); reload(); };
  return <>
    <div className="row wrap filters"><Select label="Kind of news" value={kind} onChange={setKind} options={KINDS} /><span className="find"><TextInput label="Search the news" value={text} onChange={setText} placeholder="Search the news" maxLength={100} /></span><span className="grow" />
      <span className="muted small">{shown?.updated ? `Updated ${when(shown.updated)}` : ""}</span><Button small busy={busy || shown?.loading} onClick={refresh}>Refresh</Button><Button small icon="settings" onClick={() => setManage(true)}>Sources</Button></div>
    {(symbol || counts.length > 1) && <div className="row wrap" role="group" aria-label="Filter by company">{symbol && <button type="button" className="chip pick" aria-pressed onClick={() => setSymbol("")}>{symbol}<Icon name="close" size={12} /></button>}{counts.filter(([x]) => x !== symbol).map(([x, n]) => <button key={x} type="button" className="chip pick" onClick={() => setSymbol(x)}>{x} <b>{n}</b></button>)}</div>}
    {error && !shown && <Note kind="bad">{error}</Note>}
    {groups.map(([d, items]) => <section key={d}><h3 className="day">{d}</h3><ul className="panel stories">{items.map((n) => <li key={n.id}>
      <time>{new Date(n.published * 1000).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}</time>
      <div><Out href={n.url}>{n.title}</Out>{n.summary && <p>{n.summary}</p>}<div className="row wrap"><small>{n.publisher}</small>{n.symbols.map((x) => <button key={x} type="button" className="chip pick" title={`Open the ${x} chart`} onClick={() => openChart(x)}>{x}</button>)}</div></div>
      <Button small kind="ghost" icon="spark" aria-label={`Ask the assistant about: ${n.title}`} title="Ask what this means" onClick={() => ask(`What could this story mean for markets, and which symbols would it touch? Story ${n.id}: "${n.title}" (${n.publisher})`)} /></li>)}</ul></section>)}
    {shown && !shown.items.length && <div className="empty tall">{shown.loading ? <><span className="spinner" /><p>Collecting the news.</p></> : <><h3>Nothing matches</h3><p>Try fewer words, another kind of news, or switch on more sources.</p></>}</div>}
    {manage && <Sources onClose={() => { setManage(false); reload(); }} />}
  </>;
}

// ---- Odds ----

function OddsTab() {
  const { data, error } = usePolled<Odds[]>(() => api("odds"), "odds", 600000);
  const [topic, setTopic] = useState("all"), [sort, setSort] = useState("volume");
  const list = (data ?? []).filter((x) => topic === "all" || x.topic === topic).sort((a, b) => (sort === "move" ? Math.abs(b.biggest_move) - Math.abs(a.biggest_move) : b.volume_day - a.volume_day)).slice(0, 40);
  return <>
    <div className="row wrap filters"><Segmented small label="Topic" value={topic} onChange={setTopic} options={[["all", "All"], ["economy", "Economy"], ["politics", "Politics"], ["world", "World"], ["tech", "Tech"], ["crypto", "Crypto"]]} /><span className="grow" /><Select label="Sort by" value={sort} onChange={setSort} options={[["volume", "Most traded today"], ["move", "Biggest moves today"]]} /></div>
    <p className="muted">What people betting on Polymarket expect. A chance is the price they pay, not a fact, and thinly traded questions can be far off. <Info about="these bars">The bar is the chance now. The small mark shows where it was a day ago.</Info></p>
    {error && !data && <Note kind="bad">{error}</Note>}{!data && !error && <div className="loading"><span className="spinner" /></div>}
    <div className="odds">{list.map((x) => <article key={x.id} className="panel pad"><h3><Out href={x.url}>{x.title}</Out></h3>
      <ul>{x.outcomes.map((o) => <li key={o.name}><span>{o.name}</span><b>{percent(o.chance, o.chance < 10 ? 1 : 0)}</b><small className={Math.abs(o.change) >= 0.5 ? "" : "faint"}>{Math.abs(o.change) >= 0.05 ? signedPercent(o.change, 1).replace("%", "") : "0"}</small>
        <div className="meter"><span style={{ width: `${o.chance}%` }} />{Math.abs(o.change) >= 0.5 && <i style={{ left: `${Math.min(100, Math.max(0, o.chance - o.change))}%` }} />}</div></li>)}</ul>
      <footer className="muted small">{x.more > 0 && `${x.more} more ${x.more === 1 ? "outcome" : "outcomes"}. `}${compact(x.volume_day)} traded today{x.ends && `, ends ${day(x.ends)}`}</footer></article>)}</div>
    {data && !list.length && <p className="empty">No open questions on this topic.</p>}
  </>;
}

// ---- Big money ----

function Contact({ now, onDone }: { now: string | null; onDone: (x: FilingsSetup) => void }) {
  const [email, setEmail] = useState(now ?? ""), [busy, setBusy] = useState(false);
  return <form className="panel pad contact" onSubmit={async (e) => { e.preventDefault(); setBusy(true); const r = await attempt(() => api<FilingsSetup>("filings/contact", "PUT", { email }), "Email saved"); setBusy(false); if (r) onDone(r); }}>
    <h2>Connect to US filings</h2><p>See what funds such as Berkshire Hathaway bought last quarter, and what company insiders are buying and selling. It's free. The US regulator, the SEC, asks for a contact email with each request, so it can reach whoever is running the program.</p>
    <Field label="Contact email" hint="Stored on this computer and sent only to sec.gov."><TextInput type="email" label="Contact email" value={email} onChange={setEmail} placeholder="name@example.com" /></Field><Button type="submit" kind="primary" busy={busy} disabled={!email.includes("@")}>Save email</Button></form>;
}
const ACTION: Record<string, string> = { new: "New", added: "Added", reduced: "Reduced", "sold out": "Sold out" };
function FundView({ id }: { id: string }) {
  const { data: f, error } = usePolled<Fund>(() => api(`filings/fund/${id}`), id);
  if (error) return <Note kind="bad">{error}</Note>;
  if (!f) return <div className="loading"><span className="spinner" /></div>;
  const most = Math.max(...f.moves.map((m) => Math.abs(m.traded)), 1), heavy = Math.max(...f.top.map((t) => t.weight), 1), name = (x: { name: string; option: string | null }) => <>{x.name}{x.option && <small className="muted"> {x.option} options</small>}</>;
  const old = (Date.now() - Date.parse(f.period)) / 864e5 > 200;
  return <>{old && <Note>This fund's last report covers the quarter to {day(f.period)}. It may have stopped reporting.</Note>}
    <p className="muted">Holdings on {day(f.period)} compared with {day(f.previous)}, filed {day(f.filed)}. US shares worth ${compact(f.total)} across {f.positions} positions. <Info about="these reports">Reports arrive up to 45 days after the quarter ends, and leave out short positions, cash and most foreign shares. The fund may have changed its mind since.</Info> <Out href={f.url}>Open the filing</Out></p>
    <section className="panel"><h3 className="pad-title">Biggest changes</h3><Table<FundMove & { n: number }> label="Biggest changes" rows={f.moves.map((m, n) => ({ ...m, n }))} id={(m) => m.n} empty="No changes this quarter." columns={[
      { key: "name", title: "Company", cell: name, sort: (m) => m.name }, { key: "action", title: "Change", cell: (m) => ACTION[m.action], sort: (m) => m.action },
      { key: "traded", title: "Traded, estimated", sort: (m) => m.traded, cell: (m) => <div className="diverge"><span><i className={m.traded > 0 ? "up" : "down"} style={{ width: `${(50 * Math.abs(m.traded)) / most}%`, [m.traded > 0 ? "left" : "right"]: "50%" }} /></span><b>{m.traded > 0 ? "+" : ""}{compact(m.traded)}</b></div> },
      { key: "change", title: "Shares", num: true, sort: (m) => m.change ?? 1e9, cell: (m) => (m.change === null ? "New" : signedPercent(m.change, m.action === "reduced" && m.change < -99 ? 1 : 0)) }, { key: "weight", title: "Of portfolio", num: true, sort: (m) => m.weight, cell: (m) => percent(m.weight, 1) }]} /></section>
    <section className="panel pad"><h3>Largest holdings</h3><ul className="weights">{f.top.map((t, n) => <li key={n}><span>{name(t)}</span><div className="meter"><span style={{ width: `${(100 * t.weight) / heavy}%` }} /></div><b>{percent(t.weight, 1)}</b></li>)}</ul></section></>;
}
function InsiderView({ symbol }: { symbol: string }) {
  const { data: d, error } = usePolled<Insiders>(() => api(`filings/insiders?symbol=${encodeURIComponent(symbol)}`), symbol);
  if (error) return <Note kind="bad">{error}</Note>;
  if (!d) return <div className="loading"><span className="spinner" /></div>;
  const sum = (side: string) => d.trades.filter((t) => t.side === side).reduce((a, t) => a + t.value, 0);
  return <><div className="stats"><div className="stat"><span>Bought</span><b>${compact(sum("buy"))}</b></div><div className="stat"><span>Sold</span><b>${compact(sum("sell"))}</b></div><div className="stat"><span>Reports read</span><b>{d.reports}</b><small>Since {day(d.since)}{d.more && ", newest only"}</small></div></div>
    <p className="muted">Trades by {symbol}'s own directors and executives on the open market. <Info about="insider trades">Insiders sell for many reasons, and planned sales are set up months ahead. Several insiders buying with their own money is the rarer and more telling sign.</Info></p>
    <section className="panel"><Table label="Insider trades" rows={d.trades.map((t, n) => ({ ...t, n }))} id={(t) => t.n} empty="No open-market trades in this period." columns={[
      { key: "date", title: "Date", cell: (t) => day(t.date), sort: (t) => t.date }, { key: "name", title: "Who", cell: (t) => t.name, sort: (t) => t.name }, { key: "role", title: "Role", cell: (t) => t.role },
      { key: "side", title: "Trade", cell: (t) => <><span className={t.side === "buy" ? "up" : "down"}>{t.side === "buy" ? "Bought" : "Sold"}</span>{t.planned && <small className="muted"> planned</small>}</>, sort: (t) => t.side },
      { key: "shares", title: "Shares", num: true, cell: (t) => qty(t.shares), sort: (t) => t.shares }, { key: "price", title: "Price", num: true, cell: (t) => price(t.price) }, { key: "value", title: "Value", num: true, cell: (t) => `$${compact(t.value)}`, sort: (t) => t.value }]} /></section></>;
}
function BigMoney() {
  const { data, error, reload } = usePolled<FilingsSetup>(() => api("filings"), "filings");
  const [tab, setTab] = useState<"funds" | "insiders">("funds"), [fund, setFund] = useState("1067983"), [symbol, setSymbol] = useState(""), [edit, setEdit] = useState(false);
  if (!data) return error ? <Note kind="bad">{error}</Note> : <div className="loading"><span className="spinner" /></div>;
  if (!data.contact || edit) return <Contact now={data.contact} onDone={() => { setEdit(false); reload(); }} />;
  const pick = symbol || data.companies[0]?.symbol;
  return <><div className="row wrap filters"><Segmented small label="Whose trades" value={tab} onChange={setTab} options={[["funds", "Big funds"], ["insiders", "Company insiders"]]} />
    {tab === "funds" ? <Select label="Fund" value={fund} onChange={setFund} options={data.funds.map((f) => [f.id, f.name])} /> : pick && <Select label="Company" value={pick} onChange={setSymbol} options={data.companies.map((c) => [c.symbol, `${c.name || c.symbol} (${c.symbol})`])} />}
    <span className="grow" /><Button small kind="ghost" onClick={() => setEdit(true)}>Change contact email</Button></div>
    {tab === "funds" ? <FundView id={fund} /> : pick ? <InsiderView symbol={pick} /> : <p className="empty">Add a US company to your watchlist to see its insiders.</p>}</>;
}

export default function News() {
  const tab = useApp((s) => s.newsTab), setTab = (newsTab: typeof tab) => useApp.setState({ newsTab });
  return (
    <div className="news-view">
      <section className="news-main"><Tabs label="Ideas and news" value={tab} onChange={setTab} options={[["highlights", "Highlights"], ["ideas", "Ideas"], ["notes", "Notes"], ["news", "News"], ["odds", "Betting odds"], ["money", "Big money"]]} />
        <div className="news-body" key={tab}>{tab === "highlights" ? <Highlights /> : tab === "ideas" ? <Ideas /> : tab === "notes" ? <Notes /> : tab === "news" ? <Feed /> : tab === "odds" ? <OddsTab /> : <BigMoney />}</div></section>
      <aside className="side-panel panel" aria-label="Assistant"><header className="pad-title"><h2>Assistant</h2></header>
        <Assistant ideas={["What are the three stories that matter most to markets today?", "How could today's political news affect my watchlist?", "Any science or tech breakthrough worth watching, and who benefits?", "How have your past ideas done?"]} /></aside>
    </div>
  );
}
