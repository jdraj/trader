import { useEffect, useMemo, useRef, useState } from "react";
import { api, usePolled } from "../api";
import { Payoff } from "../charts/payoff";
import { compact, day, money, percent, price, signedMoney, signedPercent } from "../format";
import { contracts, isShare, parseOption, type Kind } from "../options";
import { attempt, useApp } from "../store";
import type { LiveTicket, MoomooDetail, OptionChain, OptionSide } from "../types";
import { Button, Icon, Info, Field, Note, NumberInput, Select } from "../ui";

const START = [["AAPL", "Apple"], ["MSFT", "Microsoft"], ["NVDA", "NVIDIA"], ["TSLA", "Tesla"], ["SPY", "S&P 500 fund"], ["QQQ", "Nasdaq 100 fund"]] as const;
const short = (iso: string) => day(iso).replace(/ \d{4}$/, "");
const later = (days: number) => new Date(Date.now() + days * 86400000).toISOString().slice(0, 10);

function Chain({ c, picked, pick }: { c: OptionChain; picked: string | null; pick: (symbol: string, side: "buy" | "sell") => void }) {
  const box = useRef<HTMLDivElement>(null), split = c.rows.findIndex((r) => r.strike > c.price);
  useEffect(() => { // start at the share's price, where most trading is
    const line = box.current?.querySelector<HTMLElement>(".spot");
    if (line) box.current!.scrollTop = line.offsetTop - box.current!.clientHeight / 2;
  }, [c.symbol, c.expiry]);
  const cells = (o: OptionSide | null, kind: Kind, strike: number) => {
    const inside = kind === "call" ? strike < c.price : strike > c.price, on = o?.symbol === picked && !!o, look = `${inside ? "inside" : ""} ${on ? "on" : ""}`;
    const quote = (v: number | null | undefined, what: "Bid" | "Ask") => <td key={what} className={`num ${look}`}>{o && <button type="button" aria-pressed={on} aria-label={`${what} for the ${strike} ${kind}: ${v ? price(v) : "none"}`} onClick={() => pick(o.symbol, "buy")}>{v ? v.toFixed(2) : "–"}</button>}</td>;
    const out = [<td key="oi" className={`num ${look} extra`}>{o?.open_interest ? compact(o.open_interest) : ""}</td>, <td key="iv" className={`num ${look} extra`}>{o?.iv ? percent(o.iv * 100, 0) : ""}</td>,
      <td key="last" className={`num ${look}`}>{o?.last ? o.last.toFixed(2) : ""}</td>, quote(o?.bid, "Bid"), quote(o?.ask, "Ask")];
    return kind === "call" ? out : [out[3], out[4], out[2], out[1], out[0]];
  };
  const about = { oi: <Info about="open contracts">How many of these contracts people hold. With few of them, buying and selling prices are further apart.</Info>, iv: <Info about="expected swing">How much the price implies the share will move in a year. The higher it is, the more you pay.</Info> };
  // The outer two columns are hidden on narrower windows, so a cell that spans a side needs a version for each width.
  const heading = (name: string, when: string) => [["extra", 5], ["slim", 3]].map(([look, span]) => <th key={look} colSpan={+span} className={`chain-side ${look}`}>{name} <small>gain when {c.symbol} {when}</small></th>);
  return <div className="table-wrap chain" ref={box} tabIndex={0} role="region" aria-label={`Options on ${c.symbol} that end on ${day(c.expiry)}`}><table>
    <thead><tr>{heading("Calls", "rises")}<th />{heading("Puts", "falls")}</tr>
      <tr><th className="num extra">Open {about.oi}</th><th className="num extra">Swing {about.iv}</th><th className="num">Last</th><th className="num">Bid</th><th className="num">Ask</th><th className="strike">Strike</th><th className="num">Bid</th><th className="num">Ask</th><th className="num">Last</th><th className="num extra">Swing</th><th className="num extra">Open</th></tr></thead>
    <tbody>{c.rows.flatMap((r, i) => [
      ...(i === split ? [<tr key="spot" className="spot"><td colSpan={2} className="extra" /><td colSpan={3} /><td><span>{c.symbol} {price(c.price)}</span></td><td colSpan={3} /><td colSpan={2} className="extra" /></tr>] : []),
      <tr key={r.strike}>{cells(r.call, "call", r.strike)}<th scope="row" className="strike">{r.strike}</th>{cells(r.put, "put", r.strike)}</tr>])}</tbody></table></div>;
}

function Order({ c, o, side, setSide }: { c: OptionChain; o: OptionSide; side: "buy" | "sell"; setSide: (s: "buy" | "sell") => void }) {
  const s = useApp(), m = s.moomoo, { kind, strike } = parseOption(o.symbol)!, able = m?.accounts.filter((a) => a.options) ?? [];
  const [chosen, setChosen] = useState<string>(), account = able.find((a) => a.id === chosen) ?? able[0];
  const now = side === "buy" ? o.ask ?? o.price : o.bid ?? o.price, [count, setCount] = useState<number | null>(1), [typed, setTyped] = useState<number | null | undefined>(undefined), [ahead, setAhead] = useState(0), [busy, setBusy] = useState(false);
  useEffect(() => { setTyped(undefined); setAhead(0); }, [o.symbol, side]);
  const { data: detail } = usePolled<MoomooDetail | null>(() => (account ? api(`moomoo/accounts/${account.id}`) : Promise.resolve(null)), `${account?.id}|${s.moomooTurn > 0}|${s.reviewing}`, 15000);
  const held = detail?.positions.find((p) => p.symbol === o.symbol && p.side !== "SHORT")?.qty ?? 0;
  const limit = typed === undefined ? now && Number(now.toFixed(2)) : typed, n = count ?? 0, total = (limit ?? 0) * n * c.size;
  const even = strike + (kind === "call" ? 1 : -1) * (limit ?? 0), needed = (even / c.price - 1) * 100, middle = o.bid && o.ask ? Number(((o.bid + o.ask) / 2).toFixed(2)) : null;
  const spread = o.bid && o.ask ? (o.ask - o.bid) / ((o.ask + o.bid) / 2) : null;
  const review = async () => {
    setBusy(true);
    const t = await attempt(() => api<LiveTicket>("moomoo/tickets", "POST", { account_id: account!.id, symbol: o.symbol, side, type: "limit", qty: count, price: limit }));
    setBusy(false);
    if (t) { s.set({ reviewing: t.id }); s.loadMoomoo(); }
  };
  return <form className="ticket option-order" onSubmit={(e) => { e.preventDefault(); review(); }}>
    <div><h2>{c.symbol} {strike} {kind}</h2><p className="muted">Ends {day(c.expiry)}, {c.days === 0 ? "today" : c.days === 1 ? "tomorrow" : `in ${c.days} days`}</p></div>
    {(held > 0 || side === "sell") && <div className="sides" role="group" aria-label="Side"><button type="button" className="buy" aria-pressed={side === "buy"} onClick={() => setSide("buy")}>Buy</button><button type="button" className="sell" aria-pressed={side === "sell"} onClick={() => setSide("sell")}>Sell</button></div>}
    {!limit ? <Note>This contract has no price right now. Type one below, or choose another.</Note> : side === "buy" ? <>
      <p className="option-lead">You pay <b>{money(total, c.currency)}</b> for the right to {kind === "call" ? "buy" : "sell"} {n * c.size} {c.symbol} at {strike}. That is also the most you can lose.</p>
      <Payoff kind={kind} strike={strike} paid={limit} contracts={n || 1} size={c.size} share={c.price} name={c.symbol} currency={c.currency} iv={o.iv} rate={c.rate} years={Math.max(c.years - ahead / 365, 0)} day={c.days > ahead ? (ahead ? `Sold on ${short(later(ahead))}` : "Sold today") : null} endDay={short(c.expiry)} />
      {o.iv !== null && c.days > 1 && <label className="ahead"><span>Sell before then</span><input type="range" min={0} max={c.days - 1} value={ahead} aria-label="Days from now" aria-valuetext={ahead ? short(later(ahead)) : "Today"} onChange={(e) => setAhead(+e.target.value)} /><b>{ahead ? short(later(ahead)) : "Today"}</b></label>}
      <dl className="summary"><div><dt>Break-even on {short(c.expiry)}</dt><dd>{price(Number(even.toFixed(2)))} <span className="muted">({signedPercent(needed, 1)} from now)</span></dd></div>
        <div><dt>Chance of a profit then <Info about="the chance of a profit">Worked out from the option's own price. It says what the market expects, not what will happen, and it's often too kind to buyers.</Info></dt><dd>{o.chance === null ? "Not known" : `About ${percent(o.chance * 100, 0)}`}</dd></div>
        <div><dt>If {c.symbol} {kind === "call" ? "rises" : "falls"} by {c.currency} 1 <Info about="the effect of a move">Also called delta. It changes as the share moves.</Info></dt><dd>{o.delta === null ? "Not known" : `About ${signedMoney(Math.abs(o.delta) * n * c.size, c.currency)}`}</dd></div>
        <div><dt>Lost each day it stands still <Info about="the loss each day">Also called theta. An option loses value as its end comes closer, and faster towards the end.</Info></dt><dd>{o.theta === null ? "Not known" : `About ${money(Math.abs(o.theta) * n * c.size, c.currency)}`}</dd></div></dl></>
      : <p className="option-lead">You get about <b>{money(total, c.currency)}</b> before fees. You hold {contracts(held)} in this account.</p>}
    {spread !== null && spread > 0.1 && <p className="hint">The buying price is {percent(spread * 100, 0)} above the selling price, so you'd lose that much by selling right away.</p>}
    {!m?.on || !m.connected ? <Note><div className="row wrap">{m?.on ? m.message : "Connect Moomoo to buy this. Start with its Paper Trading account for options."}<Button small onClick={() => s.set({ view: "settings" })}>Open Settings</Button></div></Note>
      : !account ? <Note>This login has no account that can trade US options. In the Moomoo app, open Paper Trading for options, or apply for options trading on your real account.</Note> : <>
        <Field label="Account"><Select wide label="Account" value={account.id} onChange={setChosen} options={able.map((a) => [a.id, a.real ? `${a.label}, real money` : a.label])} /></Field>
        {account.real && !(m.real && m.real_options) && side === "buy" && <Note><div className="row wrap">Buying options with real money is switched off.<Button small onClick={() => s.set({ view: "settings" })}>Open Settings</Button></div></Note>}
        <div className="pair"><Field label="Contracts" hint={`One is ${c.size} shares`}><NumberInput label="Contracts" value={count} min={1} onChange={setCount} /></Field>
          <Field label="Limit price" hint="For each share" info={side === "buy" ? "You pay this price or less. At the ask, the order usually fills right away. Lower, it waits and may not fill." : "You get this price or more. At the bid, the order usually fills right away. Higher, it waits and may not fill."}><NumberInput label="Limit price" value={limit ?? null} min={0.01} unit={c.currency} onChange={setTyped} /></Field></div>
        {middle && now && middle !== limit && <button type="button" className="link small" onClick={() => setTyped(middle)}>Try the middle price, {middle.toFixed(2)}</button>}
        <Button type="submit" kind="primary" busy={busy} disabled={!count || count % 1 !== 0 || count < 1 || !limit || (side === "sell" && held < count)}>Review order</Button>
        <p className="muted center">{account.real ? "Real money. Nothing is sent until you approve it." : "Moomoo Paper Trading account. No real money."}</p></>}
  </form>;
}

export default function Options() {
  const s = useApp(), fits = isShare(s.symbol), wanted = s.pendingOption;
  const [expiry, setExpiry] = useState<string | null>(null), [symbol, setSymbol] = useState<string | null>(null), [side, setSide] = useState<"buy" | "sell">("buy");
  useEffect(() => { if (!wanted) { setExpiry(null); setSymbol(null); } }, [s.symbol]);
  useEffect(() => { // a position opens on its own contract
    if (!wanted) return;
    const o = parseOption(wanted.symbol)!;
    s.set({ symbol: o.underlying, pendingOption: null }); setExpiry(o.expiry); setSymbol(wanted.symbol); setSide(wanted.side);
  }, [wanted]);
  const { data, error, reload } = usePolled<OptionChain | null>((sig) => (fits && !wanted ? api(`options?symbol=${encodeURIComponent(s.symbol)}${expiry ? `&expiry=${expiry}` : ""}`, "GET", undefined, sig) : Promise.resolve(null)), `${s.symbol}|${expiry}|${!!wanted}`, 20000);
  const [held, setHeld] = useState<OptionChain>();
  if (data && data !== held) setHeld(data);
  const c = data ?? (held?.symbol === s.symbol && !error ? held : undefined), stale = !!c && !!expiry && c.expiry !== expiry;
  const sides = useMemo(() => new Map(c?.rows.flatMap((r) => [r.call, r.put]).filter((o): o is OptionSide => !!o).map((o) => [o.symbol, o])), [c]);
  const picked = symbol ? sides.get(symbol) : undefined, chips = useRef<HTMLDivElement>(null);
  useEffect(() => { chips.current?.querySelector('[aria-pressed="true"]')?.scrollIntoView({ block: "nearest", inline: "center" }); }, [c?.expiry]);
  const starts = <div className="row wrap center-row">{START.map(([k, name]) => <Button key={k} small onClick={() => s.set({ symbol: k })}>{name}</Button>)}</div>;
  if (!fits) return <div className="empty tall"><Icon name="options" size={28} /><h3>Options on US shares and funds</h3><p>{parseOption(s.symbol) || s.symbol.startsWith("DEMO:") ? "Choose one to see its contracts." : `There are none here for ${s.symbol}. Choose a US share or fund.`}</p>{starts}<Button kind="primary" icon="search" onClick={() => s.set({ searchOpen: "open" })}>Search</Button></div>;
  if (!c) return error ? <div className="empty tall"><Icon name="warn" size={28} /><p>{error}</p>{starts}<Button onClick={reload}>Try again</Button></div> : <div className="loading"><span className="spinner" /></div>;
  return <div className="options-view">
    <section className="panel options-main" aria-label="Contracts"><header>
      <button type="button" className="symbol-button" onClick={() => s.set({ searchOpen: "open" })}><b>{c.symbol}</b><span>{c.name}</span><Icon name="down" size={14} /></button>
      <div className="last"><b>{price(c.price)}</b><small>{c.currency}</small></div>
      <span className="muted">{c.source}{!c.open && ". The US market is closed"}</span></header>
      <div className="expiries" ref={chips} role="group" aria-label="Last day">{c.dates.map((d) => <button key={d.expiry} type="button" className="chip pick" aria-pressed={d.expiry === (expiry ?? c.expiry)} onClick={() => { setExpiry(d.expiry); setSymbol(null); }}>{d.days > 330 ? day(d.expiry) : short(d.expiry)}<small>{d.days === 0 ? "today" : `${d.days}d`}</small></button>)}</div>
      {error && <Note kind="bad">{error}</Note>}{!c.quoted && <Note>There are no buying and selling prices right now. Last prices can be old.</Note>}
      <div className={stale ? "chain-box faint" : "chain-box"} aria-busy={stale}><Chain c={c} picked={symbol} pick={(x) => { setSymbol(x); setSide("buy"); }} /></div></section>
    <aside className="panel options-side" aria-label="Your order">{picked && !stale ? <Order c={c} o={picked} side={side} setSide={setSide} /> : symbol && !stale ? <p className="empty">That contract is no longer listed.</p>
      : <div className="options-help"><h2>How options work here</h2>
        <p><b>A call</b> gains when the share rises. <b>A put</b> gains when it falls.</p>
        <p>You pay once, and that is the most you can lose. If the share doesn't move far enough before the last day, you lose all of it, and most often that happens with cheap contracts far from today's price.</p>
        <p>Choose a price in the table to see what you could gain or lose, before you order anything.</p>
        <p className="muted">Trader only buys options, and sells the ones you hold. It never sells options you don't have, because that can lose more than you put in.</p></div>}</aside></div>;
}
