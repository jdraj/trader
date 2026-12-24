import { useState, type ReactNode } from "react";
import { api, usePolled } from "../api";
import { when } from "../format";
import { attempt, useApp } from "../store";
import type { BrainStatus } from "../types";
import { Button, Confirm, Field, Info, Note, TextInput } from "../ui";

const CREATE = "https://github.com/settings/personal-access-tokens/new?name=Trader%20Brain&description=Lets%20Trader%20read%20its%20market%20data&contents=read&expires_in=366";

/** Shows its content once the Brain has data here, and otherwise says how to get it. */
export function NeedsBrain({ what, children }: { what: string; children: ReactNode }) {
  const { data: b } = usePolled<BrainStatus>(() => api("brain"), "brain", 5000);
  if (!b) return <div className="loading"><span className="spinner" /></div>;
  if (b.ready) return children;
  return <div className="panel empty tall"><h3>{b.connected ? "Getting the data" : "Connect the Brain first"}</h3><p>{b.connected ? b.message ?? "Downloading about 60 MB. This page opens when it's done." : `${what} uses the Brain, your own nightly collection of prices, company accounts and economic figures.`}</p>
    <Button kind={b.connected ? "soft" : "primary"} onClick={() => useApp.getState().set({ view: "settings" })}>Open Settings</Button></div>;
}

export function BrainSetup() {
  const [key, setKey] = useState(""), [busy, setBusy] = useState(false), [ask, setAsk] = useState(false);
  const { data: b, reload } = usePolled<BrainStatus>(() => api("brain"), "brain", 4000);
  if (!b) return null;
  const run = async (work: () => Promise<unknown>, done?: string) => { setBusy(true); const r = await attempt(work, done); setBusy(false); reload(); return r; };
  const failed = Object.keys(b.problems);
  return <><h2 className="group">Brain <Info about="the Brain">Prices, company accounts and economic figures for about 1,700 symbols, collected every night in your private GitHub repository and copied to this computer. The assistant looks up only what it needs. What it looks up is sent to your AI provider.</Info></h2>
    <section className="panel pad provider"><header><h2>Market data store</h2><span className={`chip ${b.connected ? "filled" : ""}`}>{b.connected ? "Connected" : "Not connected"}</span></header>
      {b.connected ? <>
        {b.message && <Note>{b.message}</Note>}
        <p>{b.ready ? <>Data from {when(b.updated!)}. {b.tables.reduce((n, t) => n + t.rows, 0).toLocaleString()} rows in {b.tables.length} tables.</> : b.checking ? <span className="row"><span className="spinner" />Downloading about 60 MB. You can keep using Trader.</span> : "No data yet."}</p>
        {b.ready && !!failed.length && <p className="muted">Not refreshed last night, so older figures are used: {failed.join(", ").replaceAll("_", " ")}.</p>}
        <p className="muted">The key is in {b.stored_in}. It's only sent to GitHub. New data is checked for every hour.</p>
        <div className="row wrap"><Button small busy={busy || b.checking} onClick={() => run(() => api("brain/refresh", "POST"))}>Check for new data</Button><Button small onClick={() => setAsk(true)}>Disconnect</Button></div></>
        : <form onSubmit={(e) => { e.preventDefault(); run(() => api("brain/key", "PUT", { key }), "Brain connected").then((r) => { if (r) setKey(""); }); }}>
          <Field label="GitHub key" hint={<><a href={CREATE} target="_blank" rel="noopener noreferrer">Create a key on GitHub</a>. Under Repository access, choose Only select repositories and pick {b.repo.split("/")[1]}. Under Permissions, Contents should say Read-only.</>}><TextInput type="password" label="GitHub key" value={key} onChange={setKey} placeholder="Paste your key" /></Field>
          <Button type="submit" kind="primary" busy={busy} disabled={key.trim().length < 10}>Check and save key</Button></form>}
      {ask && <Confirm title="Disconnect the Brain?" text="This removes the key and the copy of the data on this computer. Your GitHub repository stays as it is." action="Disconnect" onClose={() => setAsk(false)} onYes={() => run(() => api("brain/key", "DELETE"), "Brain disconnected")} />}
    </section></>;
}
