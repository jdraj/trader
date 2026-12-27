import { useState } from "react";
import { api, usePolled } from "../api";
import { AppSettings } from "../desktop";
import { BrainSetup } from "../panels/Brain";
import { MoomooSetup } from "../panels/Moomoo";
import { TokenTracker } from "../panels/TokenTracker";
import { attempt, useApp } from "../store";
import type { AiProvider } from "../types";
import { Button, Field, Info, Segmented, Select, Switch, TextInput } from "../ui";

const HELP: Record<string, [string, string]> = { anthropic: ["platform.claude.com/settings/keys", "Claude Console"], gemini: ["aistudio.google.com/apikey", "Google AI Studio"], openai: ["platform.openai.com/api-keys", "OpenAI's platform"], qwen: ["home.qwencloud.com", "Qwen Cloud"] };
const KEY_NOTE: Record<string, string> = { openai: "A ChatGPT subscription doesn't include this, so add credit under Billing there first.", qwen: "Choose a pay-as-you-go key in the Singapore region. Token Plan keys aren't allowed in apps like Trader." };
function Provider({ p }: { p: AiProvider }) {
  const s = useApp(), [key, setKey] = useState(""), [busy, setBusy] = useState(false);
  const { data: models, error } = usePolled<{ id: string; name: string }[]>(() => (p.stored_in ? api(`ai/${p.id}/models`) : Promise.resolve([])), `${p.id}|${p.stored_in}`);
  const save = async () => { setBusy(true); const r = await attempt(() => api<AiProvider[]>(`ai/${p.id}/key`, "PUT", { key }), `${p.label} connected`); if (r) { s.set({ ai: r }); setKey(""); } setBusy(false); };
  const list = models ?? [], options = list.map((m) => [m.id, m.name] as const);
  const change = (which: "model" | "filter") => (model: string) => attempt(async () => s.set({ ai: await api(`ai/${p.id}/${which}`, "PUT", { model }) }), "Model changed");
  return (
    <section className="panel pad provider"><header><h2>{p.label}</h2><span className={`chip ${p.stored_in ? "filled" : ""}`}>{p.stored_in ? "Connected" : "Not connected"}</span></header>
      {p.stored_in ? <>
        <Field label="Model" info={p.id === "qwen" ? "Stronger models cost more per message." : "The list comes from your own account. Stronger models cost more per message."}>{error ? <p className="error">{error}</p> : <Select wide label={`${p.label} model`} value={p.model ?? ""} onChange={change("model")}
          options={list.some((m) => m.id === p.model) ? options : [[p.model ?? "", p.model ?? "Choose a model"], ...options]} />}</Field>
        {!error && <Field label="Model that filters the news" info="Reads all new headlines and picks the few that matter. A small, cheap model is enough. The model above studies the best of them."><Select wide label={`${p.label} model that filters the news`} value={p.filter ?? ""} onChange={change("filter")}
          options={list.some((m) => m.id === p.filter) ? options : [[p.filter ?? "", p.filter ?? "Chosen at the first review"], ...options]} /></Field>}
        <p className="muted">The key is in {p.stored_in}. It's only sent to {p.label}.</p><Button small onClick={() => attempt(async () => s.set({ ai: await api(`ai/${p.id}/key`, "DELETE") }), "Key removed")}>Remove key</Button></>
        : <form onSubmit={(e) => { e.preventDefault(); save(); }}><Field label="API key" hint={<>Create one in <a href={`https://${HELP[p.id][0]}`} target="_blank" rel="noopener noreferrer">{HELP[p.id][1]}</a>. You pay {p.label} directly for what you use. {KEY_NOTE[p.id]}</>}><TextInput type="password" label={`${p.label} API key`} value={key} onChange={setKey} placeholder="Paste your key" /></Field><Button type="submit" kind="primary" busy={busy} disabled={key.trim().length < 10}>Check and save key</Button></form>}
    </section>
  );
}
export default function Settings() {
  const s = useApp(), { data: feed } = usePolled<{ yahoo: boolean; moomoo: boolean; markets: string[] }>(() => api("live"), "feed", 5000);
  return (
    <div className="page narrow"><header className="page-head"><h1>Settings</h1></header>
      <h2 className="group">AI assistant <Info about="what the AI sees">Your messages, the symbol on screen, and any prices, news, strategies and accounts the assistant looks up, including your Moomoo balances when you ask about them, are sent to the provider you choose.</Info></h2>
      <div className="providers">{s.ai.map((p) => <Provider key={p.id} p={p} />)}</div>
      <TokenTracker />
      <h2 className="group">Appearance</h2>
      <section className="panel pad rows"><div><span>Theme</span><Segmented label="Theme" value={s.theme} onChange={(theme) => s.set({ theme })} options={[["dark", "Dark"], ["light", "Light"]]} /></div>
        <div><span>Colour-blind friendly prices <Info about="colour-blind friendly prices">Shows gains in blue and losses in orange instead of green and red.</Info></span><Switch label="Colour-blind friendly prices" on={s.safeColors} onChange={(safeColors) => s.set({ safeColors })} /></div></section>
      <h2 className="group">Connections</h2>
      <section className="panel pad rows"><div><span><b>Market data</b><small>{feed?.moomoo ? `Live from Moomoo for ${feed.markets.map((m) => ({ US: "US", HK: "Hong Kong", SG: "Singapore", MY: "Malaysian" })[m]).join(" and ")} shares, and from Yahoo Finance for the rest.` : "Streams from Yahoo Finance. Free, for personal use, and late for some exchanges."}</small></span><span className={`chip ${feed && (feed.yahoo || feed.moomoo) ? "filled" : ""}`}>{!feed ? "" : feed.yahoo || feed.moomoo ? "Live" : "Connecting"}</span></div>
        <div><span><b>News and events</b><small>News, science and forum feeds, Polymarket odds and US filings. Choose sources under Ideas and news.</small></span><span className="chip filled">On</span></div></section>
      <BrainSetup />
      <MoomooSetup />
      <AppSettings />
      <p className="muted">Charts drawn with <a href="https://www.tradingview.com/" target="_blank" rel="noopener noreferrer">TradingView</a> Lightweight Charts™.</p>
    </div>
  );
}
