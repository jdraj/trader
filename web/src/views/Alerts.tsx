import { useEffect, useState } from "react";
import { api, usePolled } from "../api";
import { when } from "../format";
import { openEvent } from "../panels/Alerts";
import { attempt, useApp } from "../store";
import type { AlertEvent, AlertSpec } from "../types";
import { Button, Icon, Switch } from "../ui";

const ICON: Record<string, string> = { price: "level", move: "markets", rules: "indicator", news: "news", filing: "company", order: "warn", highlights: "news" };

export default function Alerts() {
  const s = useApp(), [busy, setBusy] = useState(0);
  const { data: events, reload } = usePolled<AlertEvent[]>(() => api("alerts/events"), `events ${s.eventsTurn}`);
  const [held, setHeld] = useState<AlertEvent[]>();
  if (events && events !== held) setHeld(events);
  const list = events ?? held;
  useEffect(() => { attempt(s.loadAlerts); }, []);
  useEffect(() => { if (s.unseen) attempt(async () => { await api("alerts/seen", "POST"); s.set({ unseen: 0 }); }); }, [s.unseen]);
  const add = (kind: AlertSpec["kind"]) => s.set({ alerting: { symbol: s.symbol, kind } });
  const act = async (id: number, work: () => Promise<unknown>, done?: string) => { setBusy(id); await attempt(async () => { try { await work(); } finally { await s.loadAlerts(); } }, done); setBusy(0); };
  return <div className="page alerts"><header className="page-head"><h1>Alerts</h1><span className="grow" /><Button kind="primary" icon="plus" onClick={() => add("price")}>New alert</Button></header>
    <div className="alerts-grid">
      <section className="panel" aria-label="Your alerts"><h2 className="pad-title">Tell me when</h2>
        {!s.alerts ? <div className="loading"><span className="spinner" /></div> : !s.alerts.length ? <div className="empty tall"><Icon name="bell" size={28} /><h3>No alerts yet</h3><p>Get a notification when a price is reached, a chart rule comes true a company files something important or big news breaks.</p><div className="row wrap"><Button onClick={() => add("price")}>A price</Button><Button onClick={() => add("rules")}>A chart rule</Button><Button onClick={() => add("filing")}>Company filings</Button><Button onClick={() => add("news")}>Major news</Button></div></div>
          : <ul className="alert-list">{s.alerts.map((a) => <li key={a.id} className={a.active ? "" : "off"}><Icon name={ICON[a.spec.kind]} /><div><b>{a.text}</b><small>{a.problem ? <span className="error">{a.problem}</span> : a.waiting ? a.waiting : a.fired ? `Last went off ${when(a.fired)}` : a.name || (a.active ? "Watching" : "")}</small></div>
            <Switch label={`${a.text}, on or off`} on={a.active} onChange={(on) => busy !== a.id && act(a.id, () => api(`alerts/${a.id}/on`, "PUT", { on }))} />
            <Button small onClick={() => s.set({ alerting: { symbol: a.symbol ?? s.symbol, alert: a } })}>Edit</Button><Button small kind="ghost" icon="trash" aria-label={`Delete alert: ${a.text}`} onClick={() => act(a.id, () => api(`alerts/${a.id}`, "DELETE"), "Alert deleted")} /></li>)}</ul>}</section>
      <section className="panel" aria-label="What happened"><header className="row between"><h2 className="pad-title">What happened</h2>{!!list?.length && <Button small kind="ghost" onClick={() => attempt(async () => { await api("alerts/events", "DELETE"); reload(); })}>Clear</Button>}</header>
        {!list?.length ? <p className="empty">Alerts that go off are listed here.</p> : <ul className="alert-list events">{list.map((e) => <li key={e.id}><Icon name={ICON[e.kind] ?? "bell"} /><div><b>{e.title}</b><span>{e.text}</span><small>{when(e.created)}{e.url && <>, <a href={e.url} target="_blank" rel="noopener noreferrer">{e.kind === "filing" ? "open the filing" : "open the story"}</a></>}</small></div>{(e.kind === "order" || e.kind === "highlights" || (e.symbol && e.kind !== "news")) && <Button small onClick={() => openEvent(e)}>{e.kind === "order" ? "Review" : e.kind === "highlights" ? "Read" : e.kind === "plan" ? "Open" : "Chart"}</Button>}</li>)}</ul>}</section>
    </div>
    <p className="muted">{window.desktop ? "Alerts work while Trader is running, also when its window is closed. They pause when you quit it or the computer sleeps. You can change this in Settings." : "Alerts work while Trader is running. They show up in this page."}</p></div>;
}
