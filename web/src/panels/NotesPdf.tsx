import { useState } from "react";
import { createPortal, flushSync } from "react-dom";
import { desktop } from "../desktop";
import { price, signedPercent, tone } from "../format";
import { attempt, useApp } from "../store";
import type { NewsNote, NoteGroup, NoteView } from "../types";
import { Button, Icon, Modal, Segmented, Switch } from "../ui";

export const VIEW: Record<NoteView, [string, string, string]> = { good: ["Looks good", "Good to consider", "check"], avoid: ["Better avoided", "Better avoided", "close"], watch: ["Watch", "Worth watching", "history"] };
export const ViewChip = ({ view }: { view: NoteView }) => <span className={`verdict ${view}`}><Icon name={VIEW[view][2]} size={13} />{VIEW[view][0]}</span>;

const full = (t: number) => new Date(t * 1000).toLocaleString("en-GB", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
const many = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`;

/** What ends up on paper. Everything else on the page is hidden while printing. */
function Paper({ groups, earlier }: { groups: NoteGroup[]; earlier: boolean }) {
  const Body = ({ n }: { n: NewsNote }) => <><p>{n.reason}</p><ul className="paper-sources">{n.evidence.map((e, x) => <li key={x}>{e.url ? <a href={e.url}>{e.title}</a> : e.title}{e.publisher && <small> {e.publisher}</small>}</li>)}</ul></>;
  const count = (v: NoteView) => groups.filter((g) => g.view === v).length;
  return createPortal(<article className="paper">
    <header><h1>Investment notes</h1><p>{many(groups.length, "investment")}: {(["good", "avoid", "watch"] as const).filter(count).map((v) => `${count(v)} ${VIEW[v][1].toLowerCase()}`).join(", ")}. Saved from Trader on {full(Date.now() / 1000)}.</p></header>
    {groups.map((g) => { const [n, ...older] = g.notes; return <section key={g.key}>
      <div className="paper-head"><h2>{g.name}{g.symbol && g.symbol !== g.name && <small> {g.symbol}</small>}</h2><ViewChip view={g.view} /></div>
      <p className="paper-facts">{full(n.created)}{g.last !== null && <>. Last price {g.currency} {price(g.last)}</>}{g.change !== null && <>, <b className={tone(Number(g.change.toFixed(1)))}>{signedPercent(g.change, 1)}</b> since {full(g.since)}</>}</p>
      <Body n={n} />
      {earlier && !!older.length && <div className="paper-older"><h3>Earlier notes</h3>{older.map((o) => <div key={o.id}><p className="paper-facts"><b>{VIEW[o.view][0]}</b>, {full(o.created)}</p><Body n={o} /></div>)}</div>}
    </section>; })}
    <footer>Notes are written by AI from the news. They are not financial advice.</footer>
  </article>, document.body);
}

export function NotesPdf({ items, start, onClose }: { items: NoteGroup[]; start: NoteView | "all"; onClose: () => void }) {
  const [groups] = useState(items); // so the list holds still while you choose
  const of = (v: NoteView | "all") => groups.filter((g) => v === "all" || g.view === v).map((g) => g.key);
  const [chosen, setChosen] = useState(() => new Set(of(start))), [earlier, setEarlier] = useState(false), [busy, setBusy] = useState(false), [printing, setPrinting] = useState(false);
  const same = (v: NoteView | "all") => { const k = of(v); return !!k.length && k.length === chosen.size && k.every((x) => chosen.has(x)); };
  const quick = (["all", "good", "avoid", "watch"] as const).find(same) ?? (chosen.size ? "some" : "none");
  const flip = (key: string) => setChosen((old) => { const next = new Set(old); if (!next.delete(key)) next.add(key); return next; });
  const picked = groups.filter((g) => chosen.has(g.key)), older = picked.reduce((n, g) => n + g.notes.length - 1, 0);
  const save = async () => {
    setBusy(true);
    flushSync(() => setPrinting(true));
    const done = await attempt(async () => {
      await document.fonts.ready;
      if (!desktop) { window.print(); return true; }
      const d = new Date(), name = `Trader notes ${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
      const r = await desktop.savePdf(name);
      if (r?.error) throw new Error(r.error);
      if (r) useApp.getState().toast(`Saved as ${r.file}`);
      return !!r;
    });
    setPrinting(false); setBusy(false);
    if (done) onClose();
  };
  return <Modal title="Save notes as a PDF" onClose={onClose} actions={<><Button onClick={onClose}>Cancel</Button>
    <Button kind="primary" icon="download" busy={busy} disabled={!chosen.size} onClick={save}>{chosen.size ? `Save ${many(chosen.size, "investment")}` : "Save"}</Button></>}>
    <Segmented small label="Choose notes" value={quick} onChange={(v) => setChosen(new Set(v === "none" || v === "some" ? [] : of(v)))} options={[["all", "All"], ["good", "Good"], ["avoid", "Avoid"], ["watch", "Watch"], ["none", "None"]]} />
    <ul className="pick-notes" aria-label="Notes to include">{groups.map((g) => <li key={g.key}><label><input type="checkbox" checked={chosen.has(g.key)} onChange={() => flip(g.key)} /><span>{g.name}{g.symbol && g.symbol !== g.name && <small> {g.symbol}</small>}</span><ViewChip view={g.view} /></label></li>)}</ul>
    <div className="switch-row"><span><b>Include earlier notes</b><small>{older ? `Adds ${many(older, "older note")} on what you chose, which makes the PDF longer.` : "What you chose has no older notes."}</small></span><Switch label="Include earlier notes" on={earlier} onChange={setEarlier} /></div>
    {!desktop && <p className="muted small">Your browser's print window opens. Choose "Save as PDF" there, or your printer.</p>}
    {printing && <Paper groups={picked} earlier={earlier} />}
  </Modal>;
}
