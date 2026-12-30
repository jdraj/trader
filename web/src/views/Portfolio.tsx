import { useEffect, useMemo, useState } from "react";
import { api, usePolled } from "../api";
import { palette } from "../charts/theme";
import { TimeChart } from "../charts/viz";
import { money, percent, price, qty, signedPercent, tone, when } from "../format";
import { attempt, useApp } from "../store";
import type { PortfolioAsk, PortfolioPage, PortfolioRole, RiskLevel, SuggestedPortfolio, WealthPage } from "../types";
import { Button, Confirm, Field, Info, Note, NumberInput, Segmented, Select, Table } from "../ui";
import { hasMore, Owned, Tick } from "./Wealth";

const LEVELS: [RiskLevel, string][] = [["low", "Lower risk"], ["medium", "Medium risk"], ["high", "Higher risk"]];
const MARKETS = ["US", "Bursa Malaysia", "Hong Kong", "Singapore", "Crypto"];
const ROLES: Record<PortfolioRole | "cash", [string, string]> = { // name, colour
  bonds: ["Bonds", "var(--series-1)"], world: ["World shares", "var(--series-3)"], country: ["Shares of one country", "color-mix(in oklab, var(--series-3) 55%, var(--panel))"], company: ["Single companies", "var(--series-2)"],
  industry: ["One industry", "color-mix(in oklab, var(--series-2) 55%, var(--panel))"], gold: ["Gold", "var(--series-4)"], coin: ["Coins", "var(--series-5)"], cash: ["Cash", "var(--neutral)"] };
const YEARS: Record<PortfolioAsk["years"], string> = { short: "Within 3 years", middle: "In 3 to 7 years", long: "After 7 years" };
const NEW: PortfolioAsk = { amount: 10000, currency: "MYR", years: "middle", spending: null, most_loss: null, markets: ["US", "Bursa Malaysia"], wishes: "", count_owned: true };
const whole = (v: number, c: string) => money(v, c === "MYR" ? "RM" : c, 0);

function Questions({ start, own, building, onCancel, onStarted }: { start: PortfolioAsk | null; own?: WealthPage; building: boolean; onCancel?: () => void; onStarted: () => void }) {
  const s = useApp(), ai = s.ai.find((a) => a.stored_in), [a, setA] = useState(start ?? NEW), [amount, setAmount] = useState<number | null>(start?.amount ?? null), [busy, setBusy] = useState(false);
  const up = (p: Partial<PortfolioAsk>) => setA((was) => ({ ...was, ...p })), cash = own?.entered.owned.cash, spending = own?.entered.spending;
  useEffect(() => { if (a.currency !== "MYR") return; if (cash) setAmount(cash); if (spending) up({ spending }); }, [cash, spending]); // what was just entered above need not be typed twice
  const send = async (provider: string | null) => { setBusy(true); const ok = await attempt(() => api("portfolio", "POST", { provider, ask: { ...a, amount, most_loss: a.most_loss || null } })); setBusy(false); if (ok) onStarted(); };
  const ready = !!amount && amount > 0 && a.markets.length > 0 && !building, toggle = (m: string) => up({ markets: a.markets.includes(m) ? a.markets.filter((x) => x !== m) : MARKETS.filter((x) => x === m || a.markets.includes(x)) });
  return <form className="panel pad portfolio-form" onSubmit={(e) => { e.preventDefault(); if (ready) send(ai?.id ?? null); }}>
    <div className="portfolio-fields">
      <Field label="Your savings"><div className="row"><NumberInput label="Your savings" value={amount} min={0} onChange={setAmount} placeholder="30000" /><Select label="Currency" value={a.currency} onChange={(currency) => up({ currency })} options={["MYR", "USD", "SGD", "HKD"].map((c) => [c, c] as const)} /></div></Field>
      <Field label="Your spending in a month" info="Six months of it is kept aside for emergencies and not invested. Leave it empty if you already have that apart."><NumberInput label="Your spending in a month" value={a.spending} min={0} onChange={(spending) => up({ spending })} unit={a.currency} placeholder="Optional" /></Field>
      <Field label="Most you could lose in a bad year" info="Trader then suggests investing less, so that a bad year should stay within this. It can't promise that."><NumberInput label="Most you could lose in a bad year" value={a.most_loss} min={0} onChange={(most_loss) => up({ most_loss })} unit={a.currency} placeholder="Optional" /></Field>
      <Field label="When will you need the money?"><Segmented label="When will you need the money?" value={a.years} onChange={(years) => up({ years })} options={Object.entries(YEARS) as [PortfolioAsk["years"], string][]} /></Field>
    </div>
    <Field label="Where to invest"><div className="baskets" role="group" aria-label="Where to invest">{MARKETS.map((m) => <button key={m} type="button" className="chip" aria-pressed={a.markets.includes(m)} onClick={() => toggle(m)}>{m}</button>)}</div></Field>
    {own && hasMore(own.entered) && <Tick on={a.count_owned !== false} onChange={(count_owned) => up({ count_owned })} label="Take what you own and earn into account" info="Gold and coins you have mean less of both here. In the medium-risk version, fixed deposits and ASB replace up to half of the bonds, and so does EPF if you need the money after 7 years. Fixed deposits and ASB also count as your six months of spending." />}
    <Field label="Anything else the assistant should know?"><textarea aria-label="Anything else the assistant should know?" value={a.wishes} maxLength={500} onChange={(e) => up({ wishes: e.target.value })} placeholder="Shariah-compliant only, or I like technology, or I already own Maybank" /></Field>
    <div className="row wrap">
      {ai ? <Button type="submit" kind="primary" icon="spark" busy={busy || building} disabled={!ready}>Suggest portfolios</Button> : <Button type="submit" kind="primary" busy={busy || building} disabled={!ready}>Build from broad funds</Button>}
      {ai ? <Button disabled={!ready} onClick={() => send(null)}>Use broad funds only</Button> : <Button onClick={() => s.set({ view: "settings" })}>Add an AI key</Button>}
      {onCancel && <Button kind="ghost" onClick={onCancel}>Cancel</Button>}
      <span className="muted small">{ai ? `The assistant chooses what to hold, and Trader calculates how much. Your answers${own && hasMore(own.entered) && a.count_owned !== false ? ", with what you own and earn," : ""} go to your AI provider, and it counts towards your daily limit for AI reviews. Broad funds only is free.` : "Without an AI key, Trader uses a short list of broad funds, bonds and gold, and can't follow your own wishes."}</span></div>
  </form>;
}

/** How the holdings outside Trader changed this portfolio. */
function OwnEffect({ p, level }: { p: SuggestedPortfolio; level: RiskLevel }) {
  const own = p.own!, c = p.ask.currency, changed = own.changed[level], left = own.month.left, less = (r: "gold" | "coin" | "bonds", what: string, why: string) => { const x = changed[r], now = (100 * p.plans[level].holdings.reduce((a, h) => a + (p.holdings.find((y) => y.symbol === h.symbol)!.role === r ? h.value : 0), 0)) / p.plans[level].amount; return x && now < x[0] - 0.5 && `${now ? "Less" : "No"} ${what}, because ${why}.`; };
  const lines = [less("gold", "gold to buy", "you already have some"), less("coin", "coins to buy", "you already have some"), less("bonds", "money in bonds", "EPF, fixed deposits or ASB do that job"),
    own.covered > 0 && `${whole(own.covered, c)} of your six months of spending is covered by your fixed deposits and ASB.`,
    left !== null && (left > 0 ? `About ${whole(left, c)} is left each month. If you invest it, add it to whichever holding is furthest below its share.` : `You spend about ${whole(-left, c)} more than you earn each month, so keep more of this within reach.`)].filter(Boolean) as string[];
  return lines.length ? <div><h4>With what you own and earn</h4><ul className="dots">{lines.map((x) => <li key={x}>{x}</li>)}</ul></div> : null;
}

function Result({ p, reload }: { p: SuggestedPortfolio; reload: () => void }) {
  const s = useApp(), [level, setLevel] = useState<RiskLevel>(p.fits), [trying, setTrying] = useState(false), [busy, setBusy] = useState(false), plan = p.plans[level], c = p.ask.currency, about = Object.fromEntries(p.holdings.map((h) => [h.symbol, h]));
  const { data: since } = usePolled<Record<RiskLevel, number | null>>(() => api(`portfolio/${p.id}/since`), `since${p.id}`);
  useEffect(() => setLevel(p.fits), [p.id]);
  const lines = useMemo(() => {
    const colors = palette(false), of = (values: number[]) => values.map((value, i) => ({ time: p.times[i], value }));
    return [...LEVELS.map(([k, name], i) => ({ name, color: colors.series[[0, 2, 1][i]], points: of(p.plans[k].line) })), { name: "World shares only", color: colors.text, dashed: true, points: of(p.world.line) }];
  }, [p.id, s.theme]);
  const cash = plan.amount - plan.invested, parts = (Object.keys(ROLES) as (PortfolioRole | "cash")[]).map((r) => ({ r, value: r === "cash" ? cash : plan.holdings.filter((h) => about[h.symbol].role === r).reduce((a, h) => a + h.value, 0) })).filter((x) => x.value > plan.amount * 0.001);
  const from = new Date(p.times[0] * 1000).getUTCFullYear(), unsure = plan.holdings.filter((h) => !about[h.symbol].lot_sure), sim = p.simulated?.[level];
  const past = (k: RiskLevel) => p.plans[k].annual_without_coins ?? p.plans[k].annual;
  const buy = (symbol: string, q: number) => s.set({ pendingOrder: { symbol, side: "buy", stop: null, target: null, qty: q }, symbol, side: "order", sideOpen: true, view: "chart" });
  const simulate = async () => {
    setBusy(true);
    await attempt(async () => {
      const r = await api<{ accounts: number[]; failed: Record<string, string> }>(`portfolio/${p.id}/simulate`, "POST", { level }), wrong = Object.keys(r.failed);
      await s.loadAccounts();
      s.toast(r.accounts.length ? `Orders placed in ${r.accounts.length} new simulation ${r.accounts.length === 1 ? "account" : "accounts"}. They fill when each market is open.${wrong.length ? ` Not placed: ${wrong.join(", ")}` : ""}` : `Nothing was placed. ${Object.values(r.failed)[0]}`, !!wrong.length);
    });
    setBusy(false); reload();
  };
  return <>
    <div className="levels" role="group" aria-label="Risk">{LEVELS.map(([k, name]) => { const x = p.plans[k]; return <button key={k} type="button" className="panel" aria-pressed={k === level} onClick={() => setLevel(k)}>
      <span className="row between"><b>{name}</b>{k === p.fits && <span className="chip filled">Fits your time</span>}</span>
      <span className="level-amount"><strong>{whole(x.invested, c)}</strong><span className="muted">to invest</span></span>
      <dl className="summary"><div><dt>Be ready to lose in a bad year</dt><dd className="down">{whole(-x.bad_year_money, c)}</dd></div>{p.own && <div><dt>That loss, out of all you own</dt><dd>{percent((100 * x.bad_year_money) / p.own.total, 1)}</dd></div>}<div><dt>Past return a year</dt><dd>{signedPercent(past(k), 1)}</dd></div><div><dt>Worst fall since {from}</dt><dd>{percent(x.worst_fall, 0)}</dd></div>
        {!!since && Date.now() / 1000 - p.created > 86400 && <div><dt>Since suggested</dt><dd className={tone(since[k])}>{signedPercent(since[k], 1)}</dd></div>}</dl></button>; })}</div>
    <p className="muted small">A bad year comes about one year in twenty, and a worse one can come. <Info about="these figures">The bad year is based on how much the holdings swung in the last 5 years, or on their worst 12 months if those were worse. In 2008, before the period shown here, world shares fell by about half.</Info>{" "}
      Past returns don't tell the next years. <Info about="past returns">In {c}, with dividends, before fees and taxes. {LEVELS.some(([k]) => p.plans[k].annual_without_coins !== null) ? `Coins are left out of this figure, because their past rise can hardly repeat. With them it was ${LEVELS.filter(([k]) => p.plans[k].annual_without_coins !== null).map(([k, n]) => `${signedPercent(p.plans[k].annual, 1)} for ${n.toLowerCase()}`).join(" and ")}. ` : ""}The holdings were chosen today, so companies that did badly are missing, which makes the past look better than it was.</Info></p>
    <div className="portfolio-top"><section className="panel pad"><h2>{LEVELS.find(([k]) => k === level)![1]}: {whole(plan.amount, c)} {p.free > plan.amount + 1 ? `of your ${whole(p.free, c)}` : ""}</h2>
      <div className="allocation"><div className="stack">{parts.map(({ r, value }) => <span key={r} title={`${ROLES[r][0]}: ${whole(value, c)}`} style={{ flexGrow: value / plan.amount, background: ROLES[r][1] }} />)}</div>
        <ul>{parts.map(({ r, value }) => <li key={r}><i style={{ background: ROLES[r][1] }} />{ROLES[r][0]}<b>{percent((100 * value) / plan.amount, 0)}</b><span>{whole(value, c)}</span></li>)}</ul></div>
      {plan.limited && <p className="muted">It's less than you have, so that a bad year should stay within the {whole(p.ask.most_loss!, c)} you could lose.</p>}
      {p.own && <OwnEffect p={p} level={level} />}
      {p.aside > 0 && <p className="muted">{whole(p.aside, c)} stays aside for six months of spending.</p>}</section>
      <section className="panel pad"><h2>{p.words ? "Why this one" : "How it's put together"}</h2>{p.words ? <><p>{p.words[level]}</p><p>{p.words.summary}</p><h4>What could go wrong</h4><ul className="dots">{p.words.risks.map((r) => <li key={r}>{r}</li>)}</ul></>
        : <p>{p.model ? "The assistant chose the holdings, but your daily limit ran out before it could explain them." : "These are broad funds, without the assistant's choice."} Calmer holdings get more money than wilder ones, and no single one gets too much.</p>}</section></div>
    <section className="panel"><header className="row wrap between pad-title"><h2>What to buy</h2>{plan.holdings.length > 0 && (sim ? <Button small onClick={() => s.set({ view: "accounts", accountsTab: "sim", accountId: sim[0] })}>See it in simulation</Button> : <Button small icon="play" busy={busy} onClick={() => setTrying(true)}>Try it in simulation</Button>)}</header>
      <Table label="What to buy" rows={plan.holdings} id={(h) => h.symbol} start={["weight", -1]} empty="Only cash. The amount is too small for these holdings at this risk." columns={[
        { key: "symbol", title: "Holding", sort: (h) => h.symbol, cell: (h) => <div className="holding"><span><button type="button" className="link" onClick={() => s.set({ symbol: h.symbol, view: "chart" })}>{h.symbol}</button> <span className="muted">{about[h.symbol].name}</span></span><small className="muted">{about[h.symbol].reason}</small></div> },
        { key: "role", title: "Kind", sort: (h) => about[h.symbol].role, cell: (h) => <span className="row"><i className="dot" style={{ background: ROLES[about[h.symbol].role][1] }} />{ROLES[about[h.symbol].role][0]}</span> },
        { key: "weight", title: "Share", num: true, sort: (h) => h.weight, cell: (h) => percent(h.weight, 1) }, { key: "value", title: "Amount", num: true, sort: (h) => h.value, cell: (h) => <b>{whole(h.value, c)}</b> },
        { key: "qty", title: "Quantity", num: true, cell: (h) => <span title={`At ${price(about[h.symbol].price)} ${about[h.symbol].currency}`}>{qty(h.qty)}</span> }, { key: "act", title: "", cell: (h) => <Button small aria-label={`Buy ${h.symbol}`} onClick={() => buy(h.symbol, h.qty)}>Buy</Button> }]} />
      <p className="muted small pad-x portfolio-foot">Buy opens the order form with the quantity filled in, and nothing is ordered until you confirm there. Prices are from {when(p.created)}.{plan.too_dear.length > 0 && ` Left out because the smallest purchase is too large for this amount: ${plan.too_dear.join(", ")}.`}{unsure.length > 0 && ` Check the lot size of ${unsure.map((h) => h.symbol).join(", ")} in Moomoo first, because Trader assumed it.`}
        {plan.holdings.some((h) => about[h.symbol].currency === "USD" && about[h.symbol].role !== "coin") && " The US keeps 30% of dividends paid to people in Malaysia."}</p></section>
    <section className="panel pad"><h2>How 100 {c} would have grown since {from} <Info about="this chart">Today's shares of each holding, set back to the plan once a year. Cash earns nothing here. Coins are left out, because their past rise would drown out the rest.</Info></h2><TimeChart lines={lines} theme={s.theme} height={260} format={(v) => money(v, "", 0)} label="Past growth of each portfolio" /></section>
    {trying && <Confirm title="Try it in simulation?" action="Try it" kind="primary" text="Trader opens a simulation account for each currency and places the orders there with pretend money." onClose={() => setTrying(false)} onYes={simulate} />}
  </>;
}

export default function Portfolio() {
  const [id, setId] = useState<number | null>(null), [asking, setAsking] = useState(false), [removing, setRemoving] = useState(false), [waiting, setWaiting] = useState(false);
  const { data: fresh, error, reload } = usePolled<PortfolioPage>(() => api(`portfolio${id ? `?id=${id}` : ""}`), `portfolio${id}`, waiting ? 2000 : 0), [kept, setKept] = useState<PortfolioPage>();
  useEffect(() => { if (!fresh) return; setKept(fresh); setWaiting(fresh.building); if (fresh.error) setAsking(true); }, [fresh]);
  const d = fresh ?? kept, { data: ownNow, error: ownError, reload: reloadOwn } = usePolled<WealthPage>(() => api("wealth"), "wealth"), [ownKept, setOwnKept] = useState<WealthPage>(), own = ownNow ?? ownKept;
  useEffect(() => { if (ownNow) setOwnKept(ownNow); }, [ownNow]);
  if (!d) return error ? <div className="page"><h1>Portfolio</h1><Note kind="bad">{error}</Note></div> : <div className="loading"><span className="spinner" /></div>;
  const p = d.current, building = d.building || waiting;
  return <div className="page"><header className="page-head"><h1>Portfolio</h1>
    {d.saved.length > 0 && !asking && !building && <><Select label="Suggestion" value={String(p?.id ?? "")} onChange={(v) => setId(+v)} options={d.saved.map((x) => [String(x.id), `${when(x.created)}, ${whole(x.amount, x.currency)}`] as const)} /><span className="grow" />
      <Button kind="ghost" icon="trash" aria-label="Delete this suggestion" onClick={() => setRemoving(true)} /><Button icon="plus" onClick={() => setAsking(true)}>New suggestion</Button></>}</header>
    {error && <Note kind="bad">{error}</Note>}{d.error && !building && <div role="alert"><Note kind="bad">{d.error}</Note></div>}
    {own ? <Owned p={own} onSaved={(w) => { setOwnKept(w); reloadOwn(); }} /> : ownError && <Note kind="bad">{ownError}</Note>}
    {building ? <div className="panel empty tall" role="status"><span className="spinner" /><h3>Working out your portfolios</h3><p>With the assistant this can take a few minutes. You can use the rest of Trader meanwhile.</p></div>
      : asking || !p ? <>{!p && <p className="muted">Answer a few questions to get three portfolios, from lower to higher risk, with how much to put in each holding.</p>}
        <Questions start={d.last_ask} own={own} building={building} onCancel={p ? () => setAsking(false) : undefined} onStarted={() => { setId(null); setAsking(false); setWaiting(true); reload(); }} /></>
      : <Result key={p.id} p={p} reload={reload} />}
    <p className="muted small">A suggestion to think over, not financial advice. The assistant and these estimates can be wrong.</p>
    {removing && p && <Confirm title="Delete this suggestion?" action="Delete" text="Simulation accounts made from it stay." onClose={() => setRemoving(false)} onYes={() => attempt(async () => { await api(`portfolio/${p.id}`, "DELETE"); setKept(undefined); setId(null); reload(); }, "Suggestion deleted")} />}
  </div>;
}
