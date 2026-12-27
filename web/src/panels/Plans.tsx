import { type ReactNode, useEffect, useMemo, useState } from "react";
import { api, usePolled } from "../api";
import { palette } from "../charts/theme";
import { TimeChart } from "../charts/viz";
import { chartDate, money, percent, price, qty, signedMoney, signedPercent, tone } from "../format";
import { attempt, useApp } from "../store";
import type { Instrument, PlanPreview, PlanSpec, PlanStep, PlanTest, StepPlan } from "../types";
import { Button, Confirm, Field, Info, Modal, Note, NumberInput, Segmented, Table } from "../ui";

export const PLAN_NAMES = { trend: "Follow the trend", dip: "Buy the dip" } as const;
type Form = { [K in keyof PlanSpec]: K extends "kind" ? PlanSpec["kind"] : number | null };
const FIRST: Form = { kind: "trend", steps: 3, budget: 2000, max_loss: 100, step_percent: 5, stop_percent: 5, target_percent: null };

/** Follows a value once it has stood still for a moment, so typing doesn't ask the server at every key. */
function useSettled<T>(value: T, wait = 400) {
  const [v, setV] = useState(value), key = JSON.stringify(value);
  useEffect(() => { const t = setTimeout(() => setV(value), wait); return () => clearTimeout(t); }, [key]);
  return v;
}

/** The order form for a plan of several buys. Starting one sends nothing: each step waits for an approval. */
export function PlanForm({ where, account, currency, picker, types, instrument }: { where: "sim" | "moomoo"; account: string; currency: string; picker: ReactNode; types: ReactNode; instrument: Instrument }) {
  const s = useApp(), [f, setF] = useState<Form>(FIRST), [busy, setBusy] = useState(false), [testing, setTesting] = useState(false);
  const up = (p: Partial<Form>) => setF({ ...f, ...p }), dip = f.kind === "dip", complete = !!(f.steps && f.budget && f.max_loss && f.step_percent && f.stop_percent), plan = f as PlanSpec;
  const wrong = where === "sim" && instrument.currency !== currency;
  const body = { plan, where, account_id: account, symbol: instrument.symbol }, asked = useSettled(complete && !wrong ? body : null), key = JSON.stringify(asked);
  const { data: p, error } = usePolled<PlanPreview | null>(() => (asked ? api("plans/preview", "POST", asked) : Promise.resolve(null)), key, 20000);
  const settled = complete && !wrong && key === JSON.stringify(body), worst = p ? Math.min(...p.rows.map((r) => r.if_stopped)) : 0;
  const start = async () => {
    setBusy(true);
    const r = await attempt(() => api<StepPlan>("plans", "POST", body));
    setBusy(false);
    if (!r) return;
    s.loadBusy().catch(() => {});
    if (where === "moomoo") s.loadMoomoo().catch(() => {});
    if (!r.waiting) return s.toast(`Plan started. ${r.message}`);
    s.toast("Plan started. Approve its first step");
    s.set(r.waiting.ticket_id ? { reviewing: r.waiting.ticket_id } : { reviewingStep: r.waiting.id });
  };
  return <form className="ticket plan-form" onSubmit={(e) => { e.preventDefault(); start(); }}>
    {picker}{types}
    <Segmented small label="Kind of plan" value={f.kind} onChange={(kind) => up({ kind, steps: kind === "dip" ? Math.min(3, f.steps ?? 3) : f.steps })} options={[["trend", PLAN_NAMES.trend], ["dip", PLAN_NAMES.dip]]} />
    <p className="muted">{dip ? "Buys again when the price falls, at most 3 times, with one stop loss below them all." : "Buys a little more each time the price rises, and moves the stop loss up with it."} You approve every step.</p>
    <div className="pair"><Field label="Budget" info="The most all steps together may cost, fees included."><NumberInput label="Budget" value={f.budget} min={1} unit={instrument.currency} onChange={(budget) => up({ budget })} /></Field>
      <Field label="Most to lose" info="Sizes are chosen so that hitting the stop loss costs no more than this, fees included. A price that jumps past the stop loss can cost more."><NumberInput label="Most to lose" value={f.max_loss} min={1} unit={instrument.currency} onChange={(max_loss) => up({ max_loss })} /></Field>
      <Field label="Steps"><NumberInput label="Steps" value={f.steps} min={2} max={dip ? 3 : 10} onChange={(steps) => up({ steps })} /></Field>
      <Field label={dip ? "Each fall" : "Each rise"} info={`How far the price ${dip ? "falls" : "rises"} from the last step before the next one.`}><NumberInput label={dip ? "Each fall" : "Each rise"} value={f.step_percent} min={0.2} max={50} unit="%" onChange={(step_percent) => up({ step_percent })} /></Field>
      <Field label="Stop loss" info={dip ? "How far below the last planned step. It never moves." : "How far below each step. It only moves up, also after the last step."}><NumberInput label="Stop loss distance" value={f.stop_percent} min={0.2} max={50} unit="%" onChange={(stop_percent) => up({ stop_percent })} /></Field>
      <Field label="Take profit" info="Optional. How far above the average price paid. It moves with each step."><NumberInput label="Take profit distance" value={f.target_percent} min={0.2} unit="%" placeholder="None" onChange={(target_percent) => up({ target_percent })} /></Field></div>
    {wrong ? <p className="hint">{instrument.symbol} trades in {instrument.currency}. Choose or create a {instrument.currency} account.</p> : error && settled ? <p className="hint" role="status">{error}</p> : p && settled ? <>
      <div className="table-wrap" tabIndex={0} role="region" aria-label="Planned steps"><table className="plan-steps"><thead><tr><th>At</th><th className="num">Buy</th><th className="num">Stop loss</th><th className="num">If stopped</th></tr></thead>
        <tbody>{p.rows.map((r) => <tr key={r.step}><td>{price(r.price)}</td><td className="num">{qty(r.qty)}</td><td className="num">{price(r.stop)}</td><td className={`num ${tone(r.if_stopped)}`}>{signedMoney(r.if_stopped)}</td></tr>)}</tbody></table></div>
      <dl className="summary"><div><dt>All steps cost</dt><dd>{money(p.rows.at(-1)!.spent, p.currency)}</dd></div><div><dt>Worst result at the stop loss</dt><dd className={tone(worst)}>{signedMoney(worst, p.currency)}</dd></div></dl></>
      : <p className="muted" role="status">{complete ? "Working out the steps" : "Fill in the figures to see the steps."}</p>}
    <div className="row"><Button disabled={!complete} onClick={() => setTesting(true)}>Test it first</Button><Button className="grow" type="submit" kind="primary" busy={busy} disabled={!p || !settled || !!error}>Start plan</Button></div>
    <p className="muted center">{where === "sim" ? "Simulation only. No real money." : "Moomoo Paper Trading account. No real money."}</p>
    {testing && <PlanTester plan={plan} symbol={instrument.symbol} onClose={() => setTesting(false)} />}
  </form>;
}

const BARS = [["1d", "Daily"], ["1h", "Hourly"]] as const;
/** How such plans would have done on past prices, one after another. */
function PlanTester({ plan, symbol, onClose }: { plan: PlanSpec; symbol: string; onClose: () => void }) {
  const s = useApp(), [bars, setBars] = useState<"1d" | "1h">("1d"), [years, setYears] = useState<"2" | "5" | "10" | "all">("5");
  const start = years === "all" || bars === "1h" ? null : new Date(Date.now() - +years * 365.25 * 86400e3).toISOString().slice(0, 10);
  const { data: r, error } = usePolled<PlanTest>(() => api("plans/test", "POST", { plan, symbol, interval: bars, start }), `${bars}|${years}`);
  const lines = useMemo(() => { const c = palette(false); return r ? [{ name: "These plans", color: c.series[0], points: r.equity }, { name: "Buy and hold", color: c.series[1], points: r.buy_hold }] : []; }, [r, s.theme, s.safeColors]);
  const m = r?.summary, cur = r?.instrument.currency ?? "";
  return <Modal wide title={`${PLAN_NAMES[plan.kind]} on ${symbol}, tested`} onClose={onClose} actions={<Button onClick={onClose}>Close</Button>}>
    <div className="row wrap"><Segmented small label="Bar size" value={bars} onChange={setBars} options={BARS} />{bars === "1d" && <Segmented small label="Period" value={years} onChange={setYears} options={[["2", "2 years"], ["5", "5 years"], ["10", "10 years"], ["all", "All"]]} />}</div>
    {error ? <Note kind="bad">{error}</Note> : !r || !m ? <div className="loading"><span className="spinner" /></div> : <>
      <p><b className={tone(m.total_return)}>{signedPercent(m.total_return, 1)}</b> on the budget of {money(r.budget, cur, 0)}, from {chartDate(r.start_time)} to {chartDate(r.end_time)}. Buying and holding made {signedPercent(m.buy_hold_return, 1)}.</p>
      {r.instrument.source === "Demo" && <Note>These prices are made up. The result says nothing about a real market.</Note>}{r.warnings.map((w) => <Note key={w}>{w}</Note>)}
      <div className="stats"><div className="stat"><span>Plans that made money</span><b>{percent(m.win_rate, 0)}</b><small>of {m.trades}</small></div><div className="stat"><span>Average plan</span><b className={tone(m.average_trade)}>{signedMoney(m.average_trade ?? 0)}</b><small>{cur}</small></div>
        <div className="stat"><span>Worst plan</span><b className={tone(r.worst)}>{signedMoney(r.worst)}</b><small>limit {money(plan.max_loss, "", 0)}</small></div><div className="stat"><span>Worst drop</span><b>{percent(-m.max_drawdown, 1)}</b><small>Holding: {percent(-(m.buy_hold_drawdown ?? 0), 1)}</small></div></div>
      <TimeChart lines={lines} theme={s.theme + s.safeColors} height={220} intraday={bars === "1h"} format={(v) => money(v, "", 0)} label="Value of the budget compared with buy and hold" />
      <p className="muted">{r.steps.map((n, i) => `${n} ${n === 1 ? "plan" : "plans"} bought ${i ? `${i + 1} steps` : "only the first step"}`).join(", ")}. A new plan starts as soon as the last one ends, and the test assumes you approve every step at once. Fees are included. Past prices don't show what comes next.</p></>}
  </Modal>;
}

/** Approves one simulated step. Steps on a Moomoo account use the dialog for its orders. */
export function ReviewStep({ id }: { id: number }) {
  const s = useApp(), [busy, setBusy] = useState(false), [problem, setProblem] = useState("");
  const { data: o, error, reload } = usePolled<PlanStep>(() => api(`plans/steps/${id}`), `step ${id}`, 10000);
  const close = () => { s.set({ reviewingStep: null }); s.loadBusy().catch(() => {}); s.loadAccounts().catch(() => {}); };
  const act = async (what: "approve" | "skip") => {
    setBusy(true); setProblem("");
    try {
      const r = await api<PlanStep>(`plans/steps/${id}/${what}`, "POST");
      s.toast(what === "skip" ? r.plan.active ? "Step skipped" : "The plan ended" : r.status === "filled" ? `Bought ${qty(r.filled)} ${r.plan.symbol} at ${price(r.fill_price)}` : r.status === "failed" ? r.message ?? "The step wasn't bought" : "Order placed. It fills when new prices arrive.", r.status === "failed");
      close();
    } catch (e) { setProblem((e as Error).message); reload(); setBusy(false); }
  };
  if (error && !o) return <Modal title="This step is gone" onClose={close} actions={<Button onClick={close}>Close</Button>}><p>{error}</p></Modal>;
  if (!o) return null;
  const p = o.plan, open = o.status === "waiting", first = !p.done;
  return <Modal title="Approve this step?" onClose={close} actions={open ? <><Button disabled={busy} onClick={() => act("skip")}>{first ? "End the plan" : "Skip this step"}</Button><Button kind="buy" busy={busy} onClick={() => act("approve")}>Buy in simulation</Button></> : <Button onClick={close}>Close</Button>}>
    <p className="review-lead">Buy {qty(o.qty)} {p.symbol}</p><p className="row wrap"><span className="money">Simulation</span><span className="muted">{p.label}. {p.name}</span></p>
    <dl className="summary"><div><dt>Step</dt><dd>{o.step} of {p.plan.steps}, {PLAN_NAMES[p.kind].toLowerCase()}</dd></div><div><dt>Price now</dt><dd>{price(p.price)}</dd></div><div><dt>About</dt><dd>{money(o.qty * o.price, p.currency)}</dd></div>
      {!!p.held && <div><dt>You hold</dt><dd>{qty(p.held)} at {price(p.average)} on average</dd></div>}
      <div><dt>Stop loss for all of them</dt><dd>{price(o.stop)}{!!p.stop && o.stop! > p.stop && <span className="muted"> (now {price(p.stop)})</span>}</dd></div>{!!o.target && <div><dt>Take profit</dt><dd>{price(o.target)}</dd></div>}
      {o.if_stopped !== null && <div><dt>If stopped after this step</dt><dd className={tone(o.if_stopped)}>{signedMoney(o.if_stopped, p.currency)}</dd></div>}</dl>
    <p><b>Why:</b> {o.reason}</p><p className="muted">Approving also approves the stop loss{o.target ? " and take profit" : ""}, which the simulation carries out by itself.</p>
    {!open && !busy && <Note>{o.message || "This step is no longer waiting for approval."}</Note>}{problem && <div role="alert"><Note kind="bad">{problem}</Note></div>}
  </Modal>;
}

/** `env` and `account` choose which plans to list. */
export function usePlans(env?: "sim" | "paper", account?: string) {
  const s = useApp(), { data = [], reload } = usePolled<StepPlan[]>(() => api("plans"), `plans|${s.reviewing}|${s.reviewingStep}|${s.moomoo?.waiting}|${s.busy?.plans}|${s.busy?.steps.map((x) => x.id)}`, 10000);
  const [held, setHeld] = useState<StepPlan[]>([]); // the last list stays while a new one loads
  if (data.length && data !== held) setHeld(data);
  return { rows: (data.length ? data : held).filter((p) => (!env || p.env === env) && (!account || p.account === account)), reload };
}

export function Plans({ rows, reload, accounts }: { rows: StepPlan[]; reload: () => void; accounts?: boolean }) {
  const s = useApp(), [ask, setAsk] = useState<StepPlan | null>(null);
  const stop = (p: StepPlan) => attempt(async () => { await api(`plans/${p.id}`, "DELETE"); reload(); s.loadBusy().catch(() => {}); if (p.env === "paper") s.loadMoomoo().catch(() => {}); }, "Plan stopped");
  const review = (p: StepPlan) => s.set(p.waiting!.ticket_id ? { reviewing: p.waiting!.ticket_id } : { reviewingStep: p.waiting!.id });
  return <><Table label="Step plans" rows={rows} id={(p) => p.id} empty="No step plans yet. On the Chart page, open Place order and choose Step plan." columns={[
    { key: "symbol", title: "Plan", sort: (p) => p.symbol, cell: (p) => <><button type="button" className="link" onClick={() => s.set({ symbol: p.symbol, view: "chart" })}>{p.symbol}</button> <small className="muted">{PLAN_NAMES[p.kind]}</small></> },
    ...(accounts ? [{ key: "account", title: "Account", cell: (p: StepPlan) => <span className="muted">{p.env === "sim" ? `Simulation: ${p.label}` : p.label}</span> }] : []),
    { key: "done", title: "Steps", num: true, cell: (p) => `${p.done} of ${p.plan.steps}` }, { key: "held", title: "Holds", num: true, cell: (p) => (p.held ? qty(p.held) : "") }, { key: "average", title: "Average", num: true, cell: (p) => (p.held ? price(p.average) : "") },
    { key: "stop", title: "Stop loss", num: true, cell: (p) => (p.held ? price(p.stop) : "") }, { key: "next", title: "Next step", num: true, cell: (p) => price(p.next) },
    { key: "result", title: "Result", num: true, sort: (p) => p.result ?? 0, cell: (p) => (p.result === null ? "" : <span className={tone(p.result)}>{signedMoney(p.result, p.currency)}</span>) },
    { key: "message", title: "Latest", cell: (p) => p.message },
    { key: "act", title: "", cell: (p) => <span className="row">{p.waiting && <Button small kind="primary" onClick={() => review(p)}>Review</Button>}{p.active ? <Button small onClick={() => (p.held ? setAsk(p) : stop(p))}>Stop</Button> : !p.waiting && <span className="chip">{p.held ? "Stopped" : "Ended"}</span>}</span> }]} />
    {!!rows.length && <p className="foot muted">Results are before fees. <Info about="step plans">Trader looks at the price while it's running. No step is ever larger than the one before it. On a Moomoo Paper Trading account, Trader also watches the stop loss and writes a sell order for you to approve.</Info></p>}
    {ask && <Confirm title={`Stop the plan for ${ask.symbol}?`} text={`It holds ${qty(ask.held)}. They stay in your account with the stop loss at ${price(ask.stop)}, which no longer moves up. No more steps are bought.`} action="Stop plan" onClose={() => setAsk(null)} onYes={() => stop(ask)} />}</>;
}
