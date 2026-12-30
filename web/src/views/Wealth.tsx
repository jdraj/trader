import { type ReactNode, useId, useState } from "react";
import { api } from "../api";
import { money, percent, qty, when } from "../format";
import { attempt } from "../store";
import type { DebtKey, IncomeKey, OwnedKey, Wealth, WealthPage } from "../types";
import { Button, Info, Note, NumberInput, Segmented } from "../ui";

const mixed = (s: string, share: number) => `color-mix(in oklab, ${s} ${share}%, var(--panel))`;
const OWNED: Record<OwnedKey, [string, string, string?]> = { // name, colour, explanation
  cash: ["Savings in the bank", "var(--neutral)", "Money you can use at any time. Trader fills it in as your savings when it suggests a portfolio."],
  gold: ["Maybank gold", "var(--series-4)", "The grams in your Maybank gold account, conventional or Islamic. Any other gold you own can go in here too."],
  epf: ["EPF", "var(--series-1)", "The total of all your EPF accounts, as i-Akaun shows it."],
  deposits: ["Fixed deposits", mixed("var(--series-1)", 65)],
  asb: ["ASB and other fixed-price funds", mixed("var(--series-1)", 40), "Funds whose price always stays at RM 1, such as ASB, ASM and Amanah Saham Malaysia 2."],
  shares: ["Shares and funds elsewhere", "var(--series-2)", "Shares, unit trusts and robo-advisers, at Moomoo or anywhere else. Trader doesn't fill in your Moomoo account by itself."],
  coins: ["Coins", "var(--series-5)", "Bitcoin and other cryptocurrency."],
  prs: ["Private retirement scheme", mixed("var(--series-2)", 55)],
  property: ["Property", "var(--series-3)", "What it would sell for today. Enter the home loan further down."],
  other: ["Something else", mixed("var(--series-3)", 55), "For example a share in a business or money you have lent."] };
const DEBTS: Record<DebtKey, [string, string?]> = { home_loan: ["Home loan"], loans: ["Car, study and other loans"], cards: ["Credit cards", "Only what you carry over from month to month."] };
const INCOME: Record<IncomeKey, [string, string?]> = {
  salary: ["Salary", "What reaches your bank account, after EPF, SOCSO and tax."], rental: ["Rent from property", "What is left after upkeep and fees. Loan payments belong in your spending."],
  dividends: ["Dividends and interest", "A usual month. Leave out EPF, because its dividend stays in EPF."], business: ["Business or side work"], other_income: ["Other income"] };
const keys = <K extends string>(o: Partial<Record<K, unknown>>) => Object.keys(o) as K[];
const rm = (v: number) => money(v, "RM", 0);
/** Anything besides bank savings, which a suggestion asks for anyway. */
export const hasMore = (w: Wealth) => keys(w.owned).some((k) => k !== "cash") || keys(w.debts).length > 0 || keys(w.income).length > 0;

export function Tick({ on, onChange, label, info, children }: { on: boolean; onChange: (v: boolean) => void; label: string; info?: string; children?: ReactNode }) {
  const id = useId();
  return <div className="tick"><span className="tick-name"><input type="checkbox" id={id} checked={on} onChange={(e) => onChange(e.target.checked)} /><label htmlFor={id}>{label}</label>{info && <Info about={label}>{info}</Info>}</span>{on && children}</div>;
}

type Values = Record<string, number | null>;
function Group({ title, items, values, onChange, unit, extra }: { title: string; items: [string, string, string?][]; values: Values; onChange: (v: Values) => void; unit?: (k: string) => string; extra?: (k: string) => ReactNode }) {
  return <fieldset className="ticks"><legend>{title}</legend>{items.map(([k, name, info]) => <Tick key={k} label={name} info={info} on={k in values} onChange={(on) => { const { [k]: _, ...rest } = values; onChange(on ? { ...rest, [k]: null } : rest); }}>
    <span className="tick-value"><NumberInput label={`${name}, ${unit?.(k) ?? "RM"}`} value={values[k] ?? null} min={0} max={1e9} unit={unit?.(k) ?? "RM"} onChange={(v) => onChange({ ...values, [k]: v })} />{extra?.(k)}</span></Tick>)}</fieldset>;
}

function Edit({ start, onSaved, onCancel }: { start: Wealth; onSaved: (w: WealthPage) => void; onCancel: () => void }) {
  const [owned, setOwned] = useState<Values>(start.owned as Values), [debts, setDebts] = useState<Values>(start.debts as Values), [goldIn, setGoldIn] = useState(start.gold_in), [busy, setBusy] = useState(false);
  const [month, setMonth] = useState<Values>({ ...(start.income as Values), ...(start.spending ? { spending: start.spending } : {}) });
  const all = [...Object.values(owned), ...Object.values(debts), ...Object.values(month)], wrong = all.some((v) => v !== null && (v < 0 || v > 1e9)), empty = all.filter((v) => !v).length;
  const filled = (v: Values) => Object.fromEntries(Object.entries(v).filter(([, x]) => x)); // ticked but left empty counts as not ticked
  const save = async () => {
    const { spending = null, ...income } = month;
    setBusy(true);
    await attempt(async () => onSaved(await api<WealthPage>("wealth", "PUT", { owned: filled(owned), gold_in: goldIn, debts: filled(debts), income: filled(income), spending: spending || null })), "Saved");
    setBusy(false);
  };
  return <form className="own-edit" onSubmit={(e) => { e.preventDefault(); if (!wrong) save(); }}>
    <p className="muted">Tick what applies to you, then enter the amount.</p>
    <div className="tick-groups">
      <Group title="What you own" items={keys(OWNED).map((k) => [k, OWNED[k][0], OWNED[k][2]])} values={owned} onChange={setOwned} unit={(k) => (k === "gold" && goldIn === "grams" ? "grams" : "RM")}
        extra={(k) => k === "gold" && <Segmented small label="Enter gold in" value={goldIn} onChange={(v) => { setGoldIn(v); setOwned({ ...owned, gold: null }); }} options={[["grams", "Grams"], ["ringgit", "RM"]]} />} />
      <div className="tick-column"><Group title="Each month" items={[...keys(INCOME).map((k): [string, string, string?] => [k, INCOME[k][0], INCOME[k][1]]), ["spending", "Spending", "Everything you pay in a usual month, with loan payments."]]} values={month} onChange={setMonth} />
        <Group title="What you owe" items={keys(DEBTS).map((k) => [k, DEBTS[k][0], DEBTS[k][1]])} values={debts} onChange={setDebts} /></div>
    </div>
    <div className="row wrap"><Button type="submit" kind="primary" busy={busy} disabled={wrong}>Save</Button><Button kind="ghost" onClick={onCancel}>Cancel</Button>
      <span className="muted small">{empty > 0 ? "Ticked boxes without an amount are left out. " : ""}This stays on your computer, unless you ask your AI about it or let it count in a suggestion.</span></div>
  </form>;
}

export function Owned({ p, onSaved }: { p: WealthPage; onSaved: (w: WealthPage) => void }) {
  const [editing, setEditing] = useState(false), w = p.entered, held = keys(OWNED).filter((k) => p.values[k] !== undefined), owed = keys(DEBTS).filter((k) => w.debts[k]), m = p.month, none = !held.length && !owed.length && !m.income && !m.spending;
  const grams = w.gold_in === "grams" ? w.owned.gold : undefined;
  if (editing) return <section className="panel pad"><h2>What you own and earn</h2><Edit start={w} onSaved={(x) => { onSaved(x); setEditing(false); }} onCancel={() => setEditing(false)} /></section>;
  if (none) return <section className="panel pad row wrap between"><div><h2>What you own and earn</h2><p className="muted">Add gold, EPF, property or your monthly income to see everything together. Suggestions can then take it into account.</p></div><Button icon="plus" onClick={() => setEditing(true)}>Add what you own</Button></section>;
  return <section className="panel pad own"><header className="row wrap between"><h2>What you own and earn</h2><Button small icon="pencil" onClick={() => setEditing(true)}>Edit</Button></header>
    <div className="own-body">
      {(held.length > 0 || owed.length > 0) && <div className="allocation"><p className="level-amount"><strong>{rm(p.net)}</strong><span className="muted">{p.debts > 0 ? "after what you owe" : "in total"}</span></p>
        {p.total > 0 && <div className="stack">{held.filter((k) => p.values[k]).map((k) => <span key={k} title={`${OWNED[k][0]}: ${rm(p.values[k]!)}`} style={{ flexGrow: p.values[k]! / p.total, background: OWNED[k][1] }} />)}</div>}
        <ul>{held.map((k) => <li key={k}><i style={{ background: OWNED[k][1] }} /><span className="own-name">{k === "gold" ? "Gold" : OWNED[k][0]}{k === "gold" && grams && p.gold_gram && <> <Info about="the value of your gold">{`${qty(grams)} grams at ${money(p.gold_gram.price, "RM")}, the world price ${when(p.gold_gram.time)}. A bank pays a few percent less when you sell.`}</Info></>}{k === "epf" && <> <Info about="your EPF">{`At the ${p.epf.rate}% EPF paid for ${p.epf.year}, this would earn about ${rm((p.values.epf! * p.epf.rate) / 100)} a year. The rate changes every year.`}</Info></>}</span>
          <b>{p.values[k] == null ? "" : percent((100 * p.values[k]!) / p.total, 0)}</b><span>{p.values[k] == null ? "No price yet" : rm(p.values[k]!)}</span></li>)}
          {owed.map((k) => <li key={k}><i /><span className="own-name">{DEBTS[k][0]}</span><b /><span className="down">{rm(-w.debts[k]!)}</span></li>)}</ul></div>}
      {(m.income > 0 || m.spending) && <div className="own-month"><h4>Each month</h4><dl className="summary">{keys(INCOME).filter((k) => w.income[k]).map((k) => <div key={k}><dt>{INCOME[k][0]}</dt><dd>{rm(w.income[k]!)}</dd></div>)}
        {m.spending && <div><dt>Spending</dt><dd>{rm(-m.spending)}</dd></div>}{m.left !== null && <div className="own-left"><dt>{m.left < 0 ? "Short by" : "Left to save or invest"}</dt><dd className={m.left < 0 ? "down" : "up"}>{rm(Math.abs(m.left))}</dd></div>}</dl>
        {m.passive > 0 && m.spending && <p className="muted">Passive income (rent, dividends and interest) covers {percent((100 * m.passive) / m.spending, 0)} of your spending.</p>}</div>}
    </div>
    {!!w.debts.cards && <Note>Pay off your credit cards before you invest. Their interest usually costs more than shares can be expected to earn.</Note>}
  </section>;
}
