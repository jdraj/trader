import { useEffect, useRef, useState } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api } from "../api";
import { attempt, useApp } from "../store";
import type { ShapeKind } from "../types";
import { Button, Icon, Info, Segmented } from "../ui";
import { type Card, TradeCard } from "./TradeCard";

interface Step { name: string; failed?: boolean; detail?: string | null; running?: boolean }
interface Message { role: "you" | "ai"; text: string; steps?: Step[]; cards?: Card[]; note?: string; error?: string; saved?: boolean; tokens?: { input: number; output: number } }
interface Chat { id: number; title: string; provider: string; updated: number }
const STEP: Record<string, string> = {
  search_symbols: "Searched symbols", get_prices: "Read prices", update_chart: "Updated the chart", study_chart: "Measured the chart", draw_on_chart: "Drew on the chart", list_strategies: "Read your strategies", save_rule_strategy: "Saved a strategy",
  save_python_strategy: "Wrote a Python strategy", run_backtest: "Ran a backtest", list_simulation_accounts: "Checked accounts", create_simulation_account: "Created an account",
  suggest_trade: "Prepared a trade for you", place_simulated_order: "Placed a simulated order", set_simulated_protection: "Set stop loss and take profit", close_simulated_position: "Closed a position", cancel_simulated_order: "Cancelled an order",
  search_news: "Searched the news", read_story: "Read a story", get_betting_odds: "Checked betting odds", get_fund_moves: "Checked a fund's filings", get_insider_trades: "Checked insider trades",
  save_idea: "Saved an idea", list_ideas: "Read your ideas", save_note: "Saved a note", list_notes: "Read your notes", file_reply: "Saved what the reply suggests", file_nothing: "Found no complete idea to save",
  get_suggested_portfolio: "Read your suggested portfolio",
  get_journal: "Read your journal", check_my_history: "Checked how you did with trades like this",
  get_market_brief: "Read the market brief", list_brain_tables: "Looked at what the Brain holds", ask_brain: "Asked the Brain",
  get_moomoo_accounts: "Checked Moomoo", propose_moomoo_order: "Wrote a Moomoo order for you to approve", get_options: "Looked at options", propose_option_order: "Wrote an options order for you to approve", list_moomoo_strategies: "Checked your strategies on Moomoo", start_moomoo_strategy: "Started a strategy on Moomoo", stop_moomoo_strategy: "Stopped a strategy on Moomoo",
  left_out: "Left out what the AI's content filter refused",
  start_automation: "Started an automation", stop_automation: "Stopped an automation",
};
const IDEAS = ["Build a strategy that buys dips in an uptrend, then test it here.", "Suggest a trade here with a stop loss and take profit, risking 1%.", "How are my simulation accounts doing?"];

const CAUTION = "The assistant can be wrong, and its suggestions aren't financial advice. You decide what to trade. Moomoo orders always wait for your approval.";

/** What to show of a reply. Models sometimes write the trade card out as tags, or add a disclaimer that the chat already shows above.
    A card written without a real one below it is shown as a plain list, so the trade isn't lost. */
export function tidy(text: string, hasCard: boolean, arriving: boolean) {
  const shown = text.replace(/(?:```\w*\s*)?<(card|suggest_trade)>([\s\S]*?)(?:<\/\1>(?:\s*```)?|$)/g, (_, _tag, inside: string) => hasCard || arriving ? "" :
    [...inside.matchAll(/<(\w+)>([^<]*)<\/\1>/g)].filter(([, k]) => k !== "type").map(([, k, v]) => `\n- **${k[0].toUpperCase()}${k.slice(1).replace(/_/g, " ")}**: ${v.trim()}`).join("") + "\n");
  return (arriving ? shown.replace(/<\w*$/, "") : shown).replace(/^[ \t>*_]*disclaimer[ \t*_]*:.*$/gim, "").trim();
}

/** The colours of the assistant's drawings, as numbers in `tints`. */
const TINT: Record<ShapeKind, number> = { level: 3, trend: 1, ray: 1, channel: 1, box: 4, fib: 0, vertical: 4, text: 5, measure: 0 };

// Kept outside the component so a reply keeps arriving when you switch screens.
let memory: { chatId: number | null; messages: Message[]; provider: string | null } = { chatId: null, messages: [], provider: null };
let running: AbortController | null = null;
const listeners = new Set<() => void>();
const push = () => listeners.forEach((f) => f());
const last = () => memory.messages[memory.messages.length - 1];
const patch = (p: Partial<Message>) => { memory.messages = [...memory.messages.slice(0, -1), { ...last(), ...p }]; push(); };

function onEvent(e: any) {
  const s = useApp.getState();
  if (e.type === "chat") { memory.chatId = e.id; memory.provider = e.provider; }
  if (e.type === "text") patch({ text: last().text + e.text });
  if (e.type === "tool") {
    const steps = last().steps ?? [];
    patch({ steps: e.state === "running" ? [...steps, { name: e.name, running: true }] : [...steps.filter((x) => !x.running), { name: e.name, failed: e.failed, detail: e.detail }], ...(e.saved && { saved: true }) });
  }
  if (e.type === "card") patch({ cards: [...(last().cards ?? []), e.card] });
  if (e.type === "chart") {
    const c = e.change, symbol = c.symbol ?? s.symbol;
    s.set({ symbol, interval: c.interval ?? s.interval, studies: c.indicators ?? s.studies });
  }
  if (e.type === "draw") {
    const had = s.drawings[e.symbol] ?? [], extra = e.indicators.filter((x: { name: string }) => !s.studies.some((y) => y.name === x.name && JSON.stringify(Object.entries(y.params).sort()) === JSON.stringify(Object.entries((x as typeof y).params).sort())));
    s.draw(e.symbol, [...(e.keep ? had : had.filter((x) => x.by !== "ai")), ...e.shapes.map((x: { kind: ShapeKind }) => ({ ...x, color: TINT[x.kind] }))]);
    if (extra.length && s.symbol === e.symbol && s.interval === e.interval) s.set({ studies: [...s.studies, ...extra].slice(0, 12) });
  }
  if (e.type === "refresh" && e.what === "ideas") s.set({ ideasTurn: s.ideasTurn + 1 });
  else if (e.type === "refresh" && e.what === "notes") s.set({ notesTurn: s.notesTurn + 1 });
  else if (e.type === "refresh" && e.what === "moomoo") s.loadMoomoo().catch(() => {});
  else if (e.type === "refresh" && e.what === "alerts") s.loadAlerts().catch(() => {});
  else if (e.type === "refresh") (e.what === "accounts" ? Promise.all([s.loadAccounts(), s.loadBusy()]) : s.loadStrategies()).catch(() => {});
  if (e.type === "backtest") s.set({ backtests: { ...s.backtests, [e.strategy_id]: e.result }, strategyId: e.strategy_id });
  if (e.type === "error") patch({ error: e.error });
  if (e.type === "done") patch({ note: e.note ?? undefined, tokens: e.tokens });
}

async function send(text: string, provider: string, wantIdeas = false, analyzeBars?: number) {
  const s = useApp.getState();
  memory.messages = [...memory.messages, { role: "you", text }, { role: "ai", text: "", steps: [] }];
  running = new AbortController(); push();
  try {
    const res = await fetch("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" }, signal: running.signal, body: JSON.stringify({ text, provider, chat_id: memory.chatId, want_ideas: wantIdeas, analyze_bars: analyzeBars, screen: { open_page: s.view, symbol: s.symbol, interval: s.interval, chart_indicators: s.studies, selected_account_id: s.accountId, selected_strategy_id: s.strategyId } }) });
    if (!res.ok || !res.body) throw new Error((await res.json().catch(() => null))?.error ?? "The assistant didn't answer.");
    const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
    for (let rest = ""; ;) {
      const { done, value } = await reader.read();
      if (done) break;
      const lines = (rest + value).split("\n"); rest = lines.pop()!;
      lines.filter(Boolean).forEach((l) => onEvent(JSON.parse(l)));
    }
  } catch (e) { patch((e as Error).name === "AbortError" ? { note: "Stopped." } : { error: (e as Error).message }); }
  patch({ steps: last().steps?.filter((x) => !x.running) });
  running = null; push();
}

/** Starts a new conversation from a button elsewhere in the app. */
export function ask(text: string, wantIdeas = false, analyzeBars?: number) {
  const s = useApp.getState(), ready = s.ai.filter((a) => a.stored_in);
  if (running) return s.toast("The assistant is still working. Wait for it to finish, or stop it.", true);
  if (!ready.length) return s.toast("Add an AI key in Settings first.", true);
  const provider = ready.find((a) => a.id === memory.provider) ?? ready[0];
  memory = { chatId: null, messages: [], provider: provider.id };
  send(text, provider.id, wantIdeas, analyzeBars);
}
/** How many bars each chart shows, so that the assistant reads the same stretch as the user. */
export const onScreen: Record<number, number> = {};
export function analyze() {
  const s = useApp.getState();
  s.set({ sideOpen: true, side: "assistant" });
  ask(`Analyze this chart: ${s.symbol}, ${({ "1d": "daily", "1wk": "weekly" } as Record<string, string>)[s.interval] ?? s.interval} bars`, false, Math.max(1, Math.round(onScreen[s.cell] ?? 160)));
}
export function useAssistantBusy() {
  const [, render] = useState(0);
  useEffect(() => { const f = () => render((n) => n + 1); listeners.add(f); return () => { listeners.delete(f); }; }, []);
  return !!running;
}

/** Files the ideas and views in a reply under Ideas and Notes. */
function SaveReply({ m }: { m: Message }) {
  const [busy, setBusy] = useState(false), chatId = memory.chatId;
  const save = async () => {
    setBusy(true);
    await attempt(async () => {
      const r = await api<{ ideas: number; notes: number }>(`chats/${chatId}/save`, "POST", { text: m.text }), s = useApp.getState();
      s.set({ ideasTurn: s.ideasTurn + 1, notesTurn: s.notesTurn + 1 });
      if (!r.ideas && !r.notes) return s.toast("There was nothing to save. An idea needs a symbol, a stop loss and a target.");
      memory.messages = memory.messages.map((x) => (x === m ? { ...x, saved: true } : x)); push();
      s.toast(`Saved ${[r.ideas && `${r.ideas} ${r.ideas === 1 ? "idea" : "ideas"}`, r.notes && `${r.notes} ${r.notes === 1 ? "note" : "notes"}`].filter(Boolean).join(" and ")}`);
    });
    setBusy(false);
  };
  if (m.saved) return <p className="saved"><Icon name="check" size={14} />Saved under Ideas and news</p>;
  return <Button small kind="ghost" icon="news" className="save-reply" busy={busy} title="Uses your AI key" onClick={save}>Save ideas and notes</Button>;
}

export function Assistant({ ideas = IDEAS }: { ideas?: string[] }) {
  const s = useApp(), [, render] = useState(0), [text, setText] = useState(""), [chats, setChats] = useState<Chat[] | null>(null);
  const end = useRef<HTMLDivElement>(null), area = useRef<HTMLTextAreaElement>(null);
  useEffect(() => { const f = () => render((n) => n + 1); listeners.add(f); return () => { listeners.delete(f); }; }, []);
  const ready = s.ai.filter((a) => a.stored_in);
  const provider = memory.provider ?? ready[0]?.id;
  useEffect(() => { const box = end.current?.parentElement; if (box) box.scrollTop = box.scrollHeight; }, [memory.messages.length, last()?.text, last()?.steps?.length, !!running]);
  useEffect(() => { if (area.current) { area.current.style.height = "auto"; area.current.style.height = `${Math.min(area.current.scrollHeight, 160)}px`; } }, [text]);
  const go = (t: string) => { if (t.trim() && !running && provider) { setText(""); send(t.trim(), provider); } };
  const fresh = () => { if (running) return; memory = { chatId: null, messages: [], provider: null }; setChats(null); push(); };
  const open = (c: Chat) => attempt(async () => { const r = await api(`chats/${c.id}`); memory = { chatId: c.id, messages: r.view, provider: r.provider }; setChats(null); push(); });
  if (!ready.length) return (
    <div className="empty tall"><Icon name="spark" size={28} /><h3>Connect an AI to use the assistant</h3><p>Add your own Anthropic, Gemini, OpenAI or Qwen API key. It can then read charts, build and test strategies, and trade in simulation.</p><Button kind="primary" onClick={() => s.set({ view: "settings" })}>Add an API key</Button></div>
  );
  return (
    <div className="assistant">
      <div className="assistant-bar">
        {memory.chatId || memory.messages.length ? <span className="muted">{s.ai.find((a) => a.id === provider)?.label}</span>
          : ready.length > 1 ? <Segmented small label="AI provider" value={provider!} onChange={(v) => { memory.provider = v; push(); }} options={ready.map((a) => [a.id, a.label.replace("Google ", "")])} /> : <span className="muted">{ready[0].label}</span>}
        {s.cautionSeen && <Info about="the assistant's suggestions">{CAUTION}</Info>}
        <span className="grow" /><Button kind="ghost" small icon="history" aria-label="Past conversations" aria-pressed={!!chats} disabled={!!running} onClick={() => (chats ? setChats(null) : attempt(async () => setChats(await api("chats"))))} />
        <Button kind="ghost" small icon="plus" aria-label="New conversation" disabled={!!running} onClick={fresh} />
      </div>
      {!s.cautionSeen && <div className="caution" role="note"><p>{CAUTION}</p><Button small onClick={() => s.set({ cautionSeen: true })}>Got it</Button></div>}
      {chats ? <ul className="chat-list">{chats.map((c) => <li key={c.id}><button type="button" onClick={() => open(c)}>{c.title}</button><Button kind="ghost" small icon="trash" aria-label={`Delete ${c.title}`} onClick={() => attempt(async () => { await api(`chats/${c.id}`, "DELETE"); if (memory.chatId === c.id) fresh(); setChats(await api("chats")); })} /></li>)}{!chats.length && <li className="empty">No past conversations.</li>}</ul>
        : <div className="messages">
          {!memory.messages.length && <div className="ideas"><h3>What would you like to do?</h3>{ideas === IDEAS && <button type="button" className="first" onClick={analyze}><Icon name="spark" size={16} /><span><b>Analyze this chart</b><small>Finds the trend, levels and Fibonacci retracements, draws the ones that matter and explains them.</small></span></button>}{ideas.map((x) => <button key={x} type="button" onClick={() => go(x)}>{x}</button>)}</div>}
          {memory.messages.map((m, i) => {
            if (m.role === "you") return <div key={i} className="you">{m.text}</div>;
            const arriving = !!running && i === memory.messages.length - 1, shown = tidy(m.text, !!m.cards?.length, arriving);
            return <div key={i} className="ai">
              {!!m.steps?.length && <ul className="steps">{m.steps.map((x, n) => <li key={n} className={x.failed ? "failed" : ""} title={x.detail ?? undefined}>{x.running ? <span className="spinner" /> : <Icon name={x.failed ? "warn" : "check"} size={13} />}{STEP[x.name] ?? x.name}{x.failed && ": didn't work"}{x.name === "file_reply" && x.detail && `. ${x.detail}`}</li>)}</ul>}
              {shown && <Markdown remarkPlugins={[remarkGfm]} disallowedElements={["img"]} components={{ a: ({ href, children }) => <a href={href} target="_blank" rel="noopener noreferrer">{children}</a> }}>{shown}</Markdown>}
              {!arriving && m.cards?.map((c) => <TradeCard key={JSON.stringify(c)} card={c} />)}
              {arriving && !shown && !m.steps?.some((x) => x.running) && <span className="thinking">Thinking</span>}
              {memory.chatId && !m.error && m.note !== "Stopped." && m.text.length > 150 && !arriving && <SaveReply m={m} />}
              {m.tokens && <p className="tokens" title="What your AI provider charges for: what it read, and what it wrote including its thinking">{(m.tokens.input + m.tokens.output).toLocaleString("en-US")} tokens</p>}{m.note && <p className="muted">{m.note}</p>}{m.error && <p className="error" role="alert">{m.error}</p>}
            </div>; })}<div ref={end} /></div>}
      <form className="composer" onSubmit={(e) => { e.preventDefault(); go(text); }}>
        <textarea ref={area} rows={1} value={text} placeholder={s.view === "news" ? "Ask about the news" : `Ask about ${s.symbol}`} aria-label="Message the assistant" onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); go(text); } }} />
        {running ? <Button kind="soft" icon="stop" aria-label="Stop" onClick={() => running?.abort()} /> : <Button type="submit" kind="primary" icon="send" aria-label="Send" disabled={!text.trim()} />}
      </form>
    </div>
  );
}
