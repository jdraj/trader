import { useEffect, useState } from "react";
import { attempt, useApp } from "./store";
import { Button, Confirm, Icon, Modal, Note, Switch } from "./ui";

type UpdateStatus =
  | { state: "unsupported" | "idle" | "checking" | "none" }
  | { state: "available" | "ready"; version: string }
  | { state: "downloading"; percent: number }
  | { state: "error"; message: string };
type OpenDJob = { state: "idle" | "unpacking" | "installing" | "done" } | { state: "downloading"; percent: number } | { state: "error"; message: string };
interface OpenDStatus { supported: boolean; installed: boolean; job: OpenDJob; autoStart: boolean }
interface BackgroundStatus { keep: boolean; login: boolean; canLogin: boolean }
interface Bridge {
  info(): Promise<{ version: string; firstRun: boolean }>;
  startFresh(): Promise<void>;
  bringOver(): Promise<{ error?: string } | null>;
  /** Prints the page to a file you choose. Resolves with null when cancelled. */
  savePdf(name: string): Promise<{ file?: string; error?: string } | null>;
  updates: { status(): Promise<UpdateStatus>; check(): Promise<UpdateStatus>; download(): Promise<UpdateStatus>; install(): Promise<void>; onChange(fn: (s: UpdateStatus) => void): () => void };
  background: { status(): Promise<BackgroundStatus>; set(change: Partial<BackgroundStatus>): Promise<BackgroundStatus> };
  onNotice(fn: (e: { kind: string; symbol: string | null; ticket_id: number | null }) => void): () => void;
  onOrders(fn: () => void): () => void;
  opend: { status(): Promise<OpenDStatus>; download(): Promise<void>; choose(): Promise<void>; cancel(): Promise<void>; launch(): Promise<void>; page(): Promise<void>; autoStart(on: boolean): Promise<void>; onChange(fn: (j: OpenDJob) => void): () => void };
}
declare global { interface Window { desktop?: Bridge } }

/** Only there in the desktop app, not in a browser. */
export const desktop = window.desktop;

function useUpdates() {
  const [s, setS] = useState<UpdateStatus>({ state: "unsupported" });
  useEffect(() => { if (!desktop) return; desktop.updates.status().then(setS); return desktop.updates.onChange(setS); }, []);
  return s;
}

const bring = () => attempt(async () => {
  const r = await desktop!.bringOver();
  if (r?.error) throw new Error(r.error);
});

/** Asks once, on the first start, whether there is an older copy to continue from. */
export function Welcome() {
  const [open, setOpen] = useState(false), [busy, setBusy] = useState(false);
  useEffect(() => { desktop?.info().then((i) => setOpen(i.firstRun)); }, []);
  if (!open) return null;
  const old = async () => { setBusy(true); await bring(); setBusy(false); };
  return <Modal title="Have you used Trader before?" onClose={() => setOpen(false)} actions={<>
    <Button disabled={busy} onClick={() => { desktop!.startFresh(); setOpen(false); }}>Start fresh</Button><Button kind="primary" busy={busy} onClick={old}>Bring over my data</Button></>}>
    <p>If you ran an earlier copy with <code>run.py</code>, choose its folder to continue with the same accounts, chats, strategies and notes. The old folder isn't changed.</p>
    <p className="muted">Close the old Trader first. You can also do this later in Settings.</p>
  </Modal>;
}

/** A quiet sign in the menu when there is a newer version. */
export function UpdateSign() {
  const u = useUpdates(), set = useApp((s) => s.set);
  if (u.state !== "available" && u.state !== "ready" && u.state !== "downloading") return null;
  const text = u.state === "ready" ? "Restart to update" : u.state === "downloading" ? `Downloading ${u.percent}%` : "Update available";
  return <button type="button" className="update-sign" aria-label={text} onClick={() => (u.state === "ready" ? desktop!.updates.install() : set({ view: "settings" }))}><Icon name="download" size={20} /><span>{text}</span></button>;
}

function UpdateRow({ version }: { version: string }) {
  const u = useUpdates();
  const text = { unsupported: "Updates work in the installed app.", idle: "", checking: "Checking for updates", none: "You have the latest version.", available: `Version ${"version" in u ? u.version : ""} is available.`,
    downloading: `Downloading, ${"percent" in u ? u.percent : 0}%`, ready: `Version ${"version" in u ? u.version : ""} is ready. Trader closes for a minute or two while it installs, then opens again.`, error: "message" in u ? u.message : "" }[u.state];
  return <div><span><b>Trader {version}</b><small role="status" className={u.state === "error" ? "error" : ""}>{text}</small></span>
    {u.state === "available" ? <Button small kind="primary" icon="download" onClick={() => desktop!.updates.download()}>Download</Button>
      : u.state === "ready" ? <Button small kind="primary" onClick={() => desktop!.updates.install()}>Restart to update</Button>
        : u.state !== "unsupported" && <Button small busy={u.state === "checking" || u.state === "downloading"} onClick={() => desktop!.updates.check()}>Check for updates</Button>}</div>;
}

function Background() {
  const [b, setB] = useState<BackgroundStatus>();
  useEffect(() => { desktop!.background.status().then(setB); }, []);
  if (!b) return null;
  const change = (c: Partial<BackgroundStatus>) => attempt(async () => setB(await desktop!.background.set(c)));
  return <><div><span><b>Keep running when the window is closed</b><small>Alerts, stop losses and strategies then keep working. Open or quit Trader from its icon next to the clock.</small></span><Switch label="Keep running when the window is closed" on={b.keep} onChange={(keep) => change({ keep })} /></div>
    {b.canLogin && <div><span><b>Start with Windows</b><small>Opens in the background when you log in to this computer.</small></span><Switch label="Start with Windows" on={b.login} onChange={(login) => change({ login })} /></div>}</>;
}

export function AppSettings() {
  const [version, setVersion] = useState(""), [ask, setAsk] = useState(false);
  useEffect(() => { desktop?.info().then((i) => setVersion(i.version)); }, []);
  if (!desktop) return null;
  return <><h2 className="group">This app</h2><section className="panel pad rows"><UpdateRow version={version} /><Background />
    <div><span><b>Bring over data from an older copy</b><small>Replaces what is in this app with the accounts, chats and strategies from a Trader folder.</small></span><Button small onClick={() => setAsk(true)}>Choose folder</Button></div></section>
    {ask && <Confirm title="Replace this app's data?" text="Accounts, chats, strategies and notes in this app are replaced by the ones from the folder you choose. A copy of the current ones is kept on this computer." action="Choose folder" onClose={() => setAsk(false)} onYes={bring} />}</>;
}

/** Gets OpenD from Moomoo, or opens it. `connect` switches the connection on afterwards. */
export function OpenDSetup({ connected, connect }: { connected: boolean; connect: () => void }) {
  const [s, setS] = useState<OpenDStatus>();
  const load = () => desktop!.opend.status().then(setS);
  useEffect(() => {
    load();
    return desktop!.opend.onChange((job) => { setS((old) => old && { ...old, job }); if (job.state === "done") { load(); connect(); } });
  }, []);
  if (!s) return null;
  if (!s.supported) return <p className="muted">Trader can only set up OpenD on Windows. On other computers, install it from Moomoo's website.</p>;
  const { job } = s, working = job.state === "downloading" || job.state === "unpacking" || job.state === "installing";
  if (working) return <div className="opend" role="status">
    <p className="row"><span className="spinner" />{job.state === "downloading" ? `Downloading OpenD from Moomoo, ${job.percent}%` : job.state === "unpacking" ? "Unpacking and checking that it comes from Moomoo" : "Follow the steps in Moomoo's installer window. Windows may ask for permission first."}</p>
    {job.state === "downloading" && <><progress max={100} value={job.percent} aria-label="Download progress" /><Button small onClick={() => desktop!.opend.cancel()}>Cancel</Button></>}</div>;
  return <div className="opend">
    {job.state === "error" && <Note kind="bad">{job.message}</Note>}
    {!s.installed ? <>
      <p>Orders go through OpenD, a free program from Moomoo that holds your login. Trader can get it from Moomoo and install it for you.</p>
      <div className="row wrap"><Button kind="primary" icon="download" onClick={() => desktop!.opend.download()}>Download and install OpenD</Button><Button onClick={() => desktop!.opend.choose()}>Use a file I have</Button><button type="button" className="link" onClick={() => desktop!.opend.page()}>Open Moomoo's download page</button></div>
      <p className="muted">The download is about 250 MB.</p></>
      : <>{!connected && <><p>OpenD is installed. Log in to it with your Moomoo account. The first time, Moomoo asks you to complete a questionnaire and agreements.</p><div><Button small onClick={() => attempt(() => desktop!.opend.launch())}>Open OpenD</Button></div></>}
        <div className="switch-row"><span><b>Open OpenD with Trader</b><small>Tick "Remember password" in OpenD to skip logging in each time.</small></span><Switch label="Open OpenD with Trader" on={s.autoStart} onChange={async (on) => { await desktop!.opend.autoStart(on); load(); }} /></div></>}
  </div>;
}
