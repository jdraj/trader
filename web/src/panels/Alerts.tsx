import { useEffect, useState } from "react";
import { api, usePolled } from "../api";
import { price, signedPercent } from "../format";
import { useTick } from "../live";
import { INTERVALS, attempt, useApp } from "../store";
import type { Alert, AlertEvent, AlertSpec, Group } from "../types";
import { Button, Field, Modal, NumberInput, Segmented, Select, Switch, TextInput } from "../ui";
import { Rules, ind } from "./Rules";

const KINDS = [["price", "Price"], ["move", "Big move"], ["rules", "Chart rule"], ["news", "News"]] as const;
const FIRST: Group = { match: "all", conditions: [{ left: ind("rsi", { length: 14, source: "close" }), op: "below", right: { kind: "number", value: 30 } }] };

/** Makes an alert, or changes one. */
export function AlertEditor() {
  const s = useApp(), old = s.alerting?.alert, spec = old?.spec, close = () => s.set({ alerting: null });
  const [kind, setKind] = useState<AlertSpec["kind"]>(spec?.kind ?? s.alerting?.kind ?? "price"), [symbol, setSymbol] = useState(old ? old.symbol ?? "" : s.alerting?.symbol ?? ""), [busy, setBusy] = useState(false);
  const [value, setValue] = useState<number | null>(spec?.kind === "price" ? spec.value : null), [percent, setPercent] = useState<number | null>(spec?.kind === "move" ? spec.percent : 5);
  const [rules, setRules] = useState<Group>(spec?.kind === "rules" ? spec.rules : FIRST), [interval, setInterval] = useState(spec?.kind === "rules" ? spec.interval : "1d"), [wait, setWait] = useState(spec?.kind === "rules" && spec.wait_for_close);
  const [about, setAbout] = useState<"major" | "symbol" | "words">(spec?.kind === "news" ? (old!.symbol ? "symbol" : spec.words ? "words" : "major") : s.alerting?.kind === "news" ? "major" : "symbol"), [words, setWords] = useState(spec?.kind === "news" ? spec.words : "");
  useEffect(() => { if (!s.watch) attempt(s.loadWatch); }, []);
  const news = kind === "news", watched = (s.watch ?? []).filter((w) => !news || !w.symbol.startsWith("DEMO:")), ready = !news || about === "symbol";
  const options = [...(symbol && !watched.some((w) => w.symbol === symbol) && !news ? [[symbol, symbol] as const] : []), ...watched.map((w) => [w.symbol, w.name && w.name !== w.symbol ? `${w.symbol}, ${w.name}` : w.symbol] as const)];
  const chosen = options.some(([v]) => v === symbol) ? symbol : options[0]?.[0] ?? "";
  const tick = useTick(kind === "price" ? chosen : undefined);
  const { data: quote } = usePolled<{ price: number; currency: string } | null>(() => (chosen && kind === "price" ? api(`quote?symbol=${encodeURIComponent(chosen)}`) : Promise.resolve(null)), `${chosen}|${kind}`);
  const now = tick?.price ?? quote?.price, side = now !== undefined && value !== null && value < now ? "below" : "above";
  const body = (): AlertSpec => (kind === "price" ? { kind, side, value: value! } : kind === "move" ? { kind, percent: percent! } : kind === "rules" ? { kind, interval, rules, wait_for_close: wait } : { kind, words: about === "words" ? words : "" });
  const ok = (ready ? !!chosen : true) && (kind === "price" ? !!value && now !== undefined : kind === "move" ? !!percent : kind === "rules" ? rules.conditions.length > 0 : about !== "words" || words.trim().length > 1);
  const save = async () => {
    setBusy(true);
    const r = await attempt(() => api<Alert>(old ? `alerts/${old.id}` : "alerts", old ? "PUT" : "POST", { symbol: ready ? chosen : null, spec: body() }), old ? "Alert changed" : "Alert set");
    setBusy(false);
    if (r) { await s.loadAlerts().catch(() => {}); close(); }
  };
  return <Modal title={old ? "Change alert" : "New alert"} wide={kind === "rules"} onClose={close} actions={<><Button onClick={close}>Cancel</Button><Button kind="primary" busy={busy} disabled={!ok} onClick={save}>{old ? "Save alert" : "Set alert"}</Button></>}>
    <Segmented label="Kind of alert" value={kind} onChange={setKind} options={KINDS} />
    {news && <Field label="Tell me about"><Segmented label="Which news" value={about} onChange={setAbout} options={[["major", "Major news"], ["symbol", "A company I watch"], ["words", "Certain words"]]} /></Field>}
    {ready && <Field label="Symbol" hint={news ? "From your watchlist." : undefined}><Select wide label="Symbol" value={chosen} onChange={setSymbol} options={options} /></Field>}
    {kind === "price" && <Field label="Price" hint={now === undefined ? "Getting the price now." : value ? `Tells you once, when it ${side === "above" ? "rises" : "falls"} to ${price(value)}. That's ${signedPercent(100 * (value / now - 1), 1)} from ${price(now)} now.` : `The price is ${price(now)} now.`}><NumberInput label="Alert price" value={value} min={0} onChange={setValue} unit={quote?.currency} /></Field>}
    {kind === "move" && <Field label="Up or down in a day by" hint="Against the close of the day before. Tells you at most once a day."><NumberInput label="Percent" value={percent} min={0.1} max={100} unit="%" onChange={setPercent} /></Field>}
    {kind === "rules" && <><Field label="Bar size"><Segmented small label="Bar size" value={interval} onChange={setInterval} options={INTERVALS} /></Field>
      <div className="framed"><Rules title="Tell me when" info="Tells you each time the rules become true, at most once a bar." group={rules} onChange={setRules} catalog={s.catalog} /></div>
      <div className="switch-row"><span><b>Wait until the bar closes</b><small>Later, but the signal can't disappear again. A daily bar counts as closed the next day.</small></span><Switch label="Wait until the bar closes" on={wait} onChange={setWait} /></div></>}
    {news && about === "major" && <p className="muted">Anything at least three outlets report at once, decisions by the US central bank, and jumps of 20 points or more in Polymarket odds.</p>}
    {news && about === "words" && <Field label="Words" hint="All of them must appear in the headline or summary."><TextInput label="Words" value={words} maxLength={100} onChange={setWords} placeholder="chip export" /></Field>}
    {news && <p className="muted">Trader looks for new stories every 15 minutes, in the sources you chose under Ideas and news.</p>}
  </Modal>;
}

/** Opens what an alert was about. */
export function openEvent(e: Pick<AlertEvent, "kind" | "symbol" | "ticket_id">) {
  const s = useApp.getState();
  if (e.kind === "order") s.set({ view: "accounts", accountsTab: "moomoo", ...(e.ticket_id && { reviewing: e.ticket_id }) });
  else if (e.kind === "highlights") s.set({ view: "news", newsTab: "highlights" });
  else if (e.kind === "news" || !e.symbol) s.set({ view: "alerts" });
  else s.set({ symbol: e.symbol, view: "chart" });
}

/** Looks for alerts that went off. They pop up here while this window is in use, and as Windows notifications otherwise. */
export function useAlertNews() {
  useEffect(() => {
    let last: number | null = null, timer: number, stopped = false;
    const run = async () => {
      if (!document.hidden) try {
        const r = await api<{ latest: number; unseen: number; events: AlertEvent[] }>(`alerts/new${last === null ? "" : `?after=${last}`}`), s = useApp.getState();
        last = r.latest;
        if (r.unseen !== s.unseen) s.set({ unseen: r.unseen });
        if (r.events.length) { s.loadAlerts().catch(() => {}); s.set({ eventsTurn: s.eventsTurn + 1 }); }
        if (r.events.some((e) => e.kind === "order")) s.loadMoomoo().catch(() => {});
        for (const e of r.events) if (Date.now() / 1000 - e.created < 15 && (!window.desktop || document.hasFocus())) s.toast(`${e.title}. ${e.text}`, false, "bell");
      } catch { /* the server is restarting */ }
      if (!stopped) timer = window.setTimeout(run, 3000);
    };
    run();
    return () => { stopped = true; clearTimeout(timer); };
  }, []);
}
