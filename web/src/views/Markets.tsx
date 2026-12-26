import { useMemo, useState } from "react";
import { api, usePolled } from "../api";
import { Card, MiniCandles, Treemap, ValueScatter, WorldMap, heat } from "../charts/research";
import { palette } from "../charts/theme";
import { Sparkline, TimeChart } from "../charts/viz";
import { change, compact, day, percent, price, signedPercent, tone, when } from "../format";
import { useTick } from "../live";
import { NeedsBrain } from "../panels/Brain";
import { ask } from "../panels/Assistant";
import { useApp } from "../store";
import type { ChartData, Economy, MapShare, MarketMap, Story, SwingRow, Swings, World, WorldItem } from "../types";
import { Button, Icon, Info, Segmented, Table, Tabs, type Column } from "../ui";

const PERIODS = [["change_1d", "1D"], ["change_1w", "1W"], ["change_1m", "1M"], ["change_3m", "3M"], ["change_6m", "6M"], ["change_1y", "1Y"]] as const;
type Period = (typeof PERIODS)[number][0];
const FULL: Record<Period, number> = { change_1d: 3, change_1w: 7, change_1m: 12, change_3m: 25, change_6m: 35, change_1y: 60 };
const stamp = (day: string) => Date.parse(`${day}T00:00:00Z`) / 1000;
const openChart = (symbol: string) => useApp.getState().set({ symbol, interval: "1d", view: "chart" });
const openCompany = (symbol: string) => useApp.getState().set({ symbol, view: "company" });
const Wait = ({ error, retry }: { error?: string; retry: () => void }) => (error ? <div className="empty tall"><Icon name="warn" size={28} /><p>{error}</p><Button onClick={retry}>Try again</Button></div> : <div className="loading"><span className="spinner" /></div>);

// ---- Overview ----

/** The page's own prices are up to a minute old, so the live one goes over them where there is one. */
function useNow(i: WorldItem): WorldItem {
  const t = useTick(i.symbol);
  if (!t || t.change_percent === null) return i;
  return { ...i, price: t.price, change_percent: t.change_percent, change: t.price - t.price / (1 + t.change_percent / 100) };
}
function Tile({ i: item, picked, onPick }: { i: WorldItem; picked: string; onPick: (s: string) => void }) {
  const i = useNow(item);
  return <button type="button" className="tile" aria-pressed={i.symbol === picked} onClick={() => onPick(i.symbol)}><span>{i.name}</span>
    <b className={tone(i.change_percent)}>{price(i.price)}</b><small className={tone(i.change_percent)}><span>{change(i.change, i.price)} </span>{signedPercent(i.change_percent)}</small><Sparkline values={i.spark} up={i.change >= 0} /></button>;
}
function Detail({ item: of }: { item: WorldItem }) {
  const item = useNow(of);
  const theme = useApp((s) => s.theme + s.safeColors);
  const { data, error, reload } = usePolled<ChartData>((s) => api("chart", "POST", { symbol: item.symbol, interval: "1d" }, s), item.symbol);
  const bars = useMemo(() => data?.times.map((time, i) => ({ time, open: data.open[i], high: data.high[i], low: data.low[i], close: data.close[i], volume: data.volume[i] })).slice(-66) ?? [], [data]);
  const last = bars.at(-1), year = useMemo(() => (data ? { hi: Math.max(...data.high.slice(-252)), lo: Math.min(...data.low.slice(-252)) } : null), [data]);
  return <section className="panel detail"><header><div><h2>{item.name}</h2><small className="muted">{item.symbol}</small></div><Button small icon="chart" onClick={() => openChart(item.symbol)}>Chart</Button></header>
    <div className="detail-price"><strong className={tone(item.change_percent)}>{price(item.price)}</strong><b className={tone(item.change_percent)}>{change(item.change, item.price)} {signedPercent(item.change_percent)}</b></div>
    {last && year && <dl className="facts">{([["Open", last.open], ["High", last.high], ["Low", last.low], ["1-year high", year.hi], ["1-year low", year.lo]] as const).map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{price(v)}</dd></div>)}{last.volume > 0 && <div><dt>Volume</dt><dd>{compact(last.volume)}</dd></div>}</dl>}
    {bars.length ? <MiniCandles bars={bars} theme={theme} /> : <Wait error={error} retry={reload} />}</section>;
}
function Movers() {
  const [market, setMarket] = useState<"US" | "Bursa Malaysia">("US"), [up, setUp] = useState<"up" | "down">("up");
  const { data, error } = usePolled<MarketMap>(() => api(`market?market=${encodeURIComponent(market)}`), `movers ${market}`);
  const rows = useMemo(() => [...(data?.shares ?? [])].filter((s) => s.change_1d != null).sort((a, b) => (up === "up" ? b.change_1d! - a.change_1d! : a.change_1d! - b.change_1d!)).slice(0, 12), [data, up]);
  return <section className="panel movers"><header><h2>Biggest moves</h2><Segmented small label="Direction" value={up} onChange={setUp} options={[["up", "Up"], ["down", "Down"]]} /></header>
    <div className="row pad-x"><Segmented small label="Market" value={market} onChange={setMarket} options={[["US", "US"], ["Bursa Malaysia", "Bursa"]]} />{data && <small className="muted">Close of {data.day.slice(8)}/{data.day.slice(5, 7)}</small>}</div>
    {error ? <p className="empty">{error}</p> : <ul>{rows.map((s) => <li key={s.symbol}><button type="button" onClick={() => openCompany(s.symbol)}><b>{s.symbol.replace(".KL", "")}</b><span>{s.name}</span><em className={tone(s.change_1d)}>{signedPercent(s.change_1d)}</em></button></li>)}</ul>}</section>;
}
function Headlines() {
  const { data, error } = usePolled<{ items: Story[]; loading: boolean }>(() => api("news"), "headlines", 15000);
  return <aside className="panel headlines" aria-label="News"><header><h2>News</h2><Button small kind="ghost" onClick={() => useApp.getState().set({ view: "news" })}>More</Button></header>
    {error ? <p className="empty">{error}</p> : !data?.items.length && <div className="loading"><span className="spinner" /></div>}<ul>{data?.items.slice(0, 40).map((n) => <li key={n.id}><a href={n.url} target="_blank" rel="noopener noreferrer">{n.title}</a><small>{n.publisher}, {when(n.published)}</small></li>)}</ul></aside>;
}
function Overview() {
  const { data, error, reload } = usePolled<World>(() => api("world"), "world", 60000);
  const [picked, setPicked] = useState("^GSPC");
  if (!data) return <Wait error={error} retry={reload} />;
  const all = data.groups.flatMap((g) => g.items), item = all.find((i) => i.symbol === picked) ?? all[0], world = data.groups.find((g) => g.name === "World indices")?.items ?? [];
  return <div className="overview">
    <div className="overview-main">
      <section className="panel world-panel" aria-label="World indices"><WorldMap items={world} picked={item.symbol} onPick={setPicked} /><div className="world-side">{world.map((i) => <Tile key={i.symbol} i={i} picked={item.symbol} onPick={setPicked} />)}</div></section>
      <section className="panel tiles">{data.groups.filter((g) => g.name !== "World indices").map((g) => <div key={g.name}><h2>{g.name}</h2><div>{g.items.map((i) => <Tile key={i.symbol} i={i} picked={item.symbol} onPick={setPicked} />)}</div></div>)}
        <small className="muted">Live where the exchange allows it, otherwise from Yahoo Finance at {when(data.updated)}. Some exchanges lag 15 minutes or more. Small charts show three months, and changes are against the day before.</small></section>
    </div>
    <div className="overview-side"><Detail item={item} /><Movers /></div>
    <Headlines /></div>;
}

// ---- One market ----

function Shares({ market }: { market: "US" | "Bursa Malaysia" }) {
  const [period, setPeriod] = useState<Period>("change_1d"), symbol = useApp((s) => s.symbol);
  const { data, error, reload } = usePolled<MarketMap>(() => api(`market?market=${encodeURIComponent(market)}`), market);
  if (!data) return <Wait error={error} retry={reload} />;
  const us = market === "US", rising = data.shares.filter((s) => (s.above_200_day ?? 0) > 0).length, up = data.shares.filter((s) => (s[period] ?? 0) > 0).length;
  const sectors = [...data.sectors].sort((a, b) => ((b[period] as number) ?? 0) - ((a[period] as number) ?? 0));
  return <div className="cards">
    <Card className="full" title={us ? "S&P 500 map" : "Bursa Malaysia map"} info={<Info about="this map">Each box is a share. Its size is {us ? "the company's market value" : "how much of it is traded a day"}, and its colour is the change over the period you choose. Click one to open the company.</Info>} end={<Segmented small label="Period" value={period} onChange={setPeriod} options={PERIODS} />}>
      <p className="muted">{up} of {data.shares.length} shares rose, and {rising} are above their 200-day average. Prices from the close of {day(data.day)}.</p>
      <Treemap shares={data.shares} period={period} full={FULL[period]} size={data.size} height={460} onPick={openCompany} />
      <div className="heat-key"><span>{percent(-FULL[period], 0)}</span>{[-1, -0.6, -0.25, 0, 0.25, 0.6, 1].map((k) => <i key={k} style={{ background: heat(k * FULL[period], FULL[period]) }} />)}<span>{signedPercent(FULL[period], 0)}</span></div></Card>
    <Card className={us ? "" : "full"} title="Sectors" info={<Info about="the sector figures">The middle share of each sector: half did better, half did worse. Rising is the share of its companies above their 200-day average.</Info>}>
      <div className="table-wrap"><table className="heatmap wide"><thead><tr><th>Sector</th>{PERIODS.map(([k, t]) => <th key={k} className="num">{t}</th>)}<th className="num">Rising</th>{us && <th className="num">P/E</th>}</tr></thead>
        <tbody>{sectors.map((s) => <tr key={s.sector}><th scope="row">{s.sector}</th>{PERIODS.map(([k]) => <td key={k}><span style={{ background: heat(s[k] as number, FULL[k] * 0.6) }}>{signedPercent(s[k] as number, 1)}</span></td>)}<td className="num">{percent(s.rising, 0)}</td>{us && <td className="num">{s.pe?.toFixed(0) ?? "n/a"}</td>}</tr>)}</tbody></table></div></Card>
    {us && <Card title="Price against growth" info={<Info about="this chart">Price to earnings is the share price against a year of profit. Low and to the right means growing fast for its price, which can also mean that investors expect the growth to end.</Info>}><ValueScatter shares={data.shares as MapShare[]} picked={symbol} onPick={openCompany} /></Card>}
  </div>;
}

// ---- What may swing ----

const SWING_GROUPS = ["Industries", "US shares", "Bursa shares", "Currencies", "Commodities", "Crypto", "Indices and funds"].map((g): [string, string] => [g, g]);
/** The score can't tell up from down, so the assistant looks for what could decide it. */
function askWhy(r: SwingRow) {
  const s = useApp.getState();
  if (s.ai.some((a) => a.stored_in)) s.set({ ...(r.symbol ? { symbol: r.symbol } : {}), view: "chart", interval: "1d", side: "assistant", sideOpen: true });
  const what = r.symbol ? `${r.name === r.symbol ? r.symbol : `${r.name} (${r.symbol})`} has a ${percent(r.chance, 0)} chance of moving more than ${percent(r.big_move!, 1)} in the next five trading days, by Trader's swing score. Reasons: ${r.why}.`
    : `The ${r.sector} industry on ${r.market === "US" ? "the US market" : "Bursa Malaysia"} has a swing score of ${r.times_usual.toFixed(1)} times usual. The most restless companies are ${r.top!.join(", ")}.`;
  ask(`${what} The score can't tell up from down. Look through recent news and official announcements, then tell me what could push it up, what could push it down, and what to watch and when. Give the source and date of each. Say so plainly if nothing favours either side, and don't suggest an order.`);
}
function SwingList() {
  const [group, setGroup] = useState("Industries"), industries = group === "Industries";
  const { data, error, reload } = usePolled<Swings>(() => api(`swings?group=${encodeURIComponent(group)}`), `swings ${group}`);
  const open = (r: SwingRow) => (group.endsWith("shares") ? openCompany(r.symbol!) : openChart(r.symbol!));
  const columns: Column<SwingRow>[] = [
    industries ? { key: "name", title: "Industry", sort: (r) => r.sector!, cell: (r) => <span className="link two">{r.sector}<small>{r.market === "US" ? "US" : "Bursa Malaysia"}, {r.shares} shares</small></span> }
      : { key: "name", title: "Name", sort: (r) => r.name!, cell: (r) => <button type="button" className="link two" onClick={() => open(r)}>{r.symbol}{r.name !== r.symbol && <small>{r.name}</small>}</button> },
    { key: "times", title: "Against usual", num: true, sort: (r) => r.times_usual, cell: (r) => <b className={r.times_usual >= 1.5 ? "hint" : ""}>{r.times_usual.toFixed(1)}×</b> },
    { key: "chance", title: "Chance of a big swing", num: true, sort: (r) => r.chance, cell: (r) => percent(r.chance, 0) },
    ...(industries ? [] : [{ key: "big", title: "Big means over", num: true, sort: (r: SwingRow) => r.big_move!, cell: (r: SwingRow) => `±${percent(r.big_move!, 1)}` }]),
    { key: "move", title: "Average move", num: true, sort: (r) => r.expected_move, cell: (r) => `±${percent(r.expected_move, 1)}` },
    { key: "why", title: industries ? "Most restless" : "Why", cell: (r) => <span className="swing-why">{industries ? <>{r.top!.map((t) => <button key={t} type="button" className="link" onClick={() => openCompany(t)}>{t}</button>)}{!!r.results && <span className="muted">{r.results} with results due</span>}</> : r.why}</span> },
    { key: "ask", title: "", cell: (r) => <Button small icon="spark" aria-label={`What could move ${r.symbol ?? r.sector}?`} onClick={() => askWhy(r)}>What could move it?</Button> },
  ];
  const top = Math.max(0, ...(data?.rows ?? []).map((r) => r.times_usual)), t = data?.test;
  return <div className="cards"><Card className="full" title="What may swing" info={<Info about="the swing score">The chance of a move more than twice the usual size in the next five trading days, up or down. It comes from how much something has swung lately, the VIX fear index, its chart and, for US shares, the coming results day. An industry shows the average of its shares.</Info>}
    end={<Segmented small label="Group" value={group} onChange={setGroup} options={SWING_GROUPS} />}>
    {!data ? <Wait error={error} retry={reload} /> : <>
      <p>This says how much, <b>not which way</b>. In tests, nothing told up from down better than a coin toss.{t && <> From {t.since} to {t.until}, a big swing followed {percent(t.flagged, 0)} of the time for {industries ? "the top tenth of shares" : "the top tenth of this list"}, and {percent(t.any_time, 0)} for all of them.{industries && " For whole industries the score is a weaker guide."}</>}</p>
      {top > 0 && top < 1.25 && <p className="muted">Nothing stands out right now. The highest is {top.toFixed(1)} times its usual chance.</p>}
      <Table key={group} label={`${group} that may swing`} rows={data.rows} columns={columns} id={(r) => r.symbol ?? `${r.market} ${r.sector}`} empty="No scores for this group yet." />
      <p className="muted">From the close of {day(data.day)}. Asking what could move it uses your AI key.</p></>}</Card></div>;
}

// ---- Economy ----

function EconomyTab() {
  const theme = useApp((s) => s.theme + s.safeColors), colors = useMemo(() => palette(false), [theme]), [country, setCountry] = useState<"Malaysia" | "US">("Malaysia");
  const { data, error, reload } = usePolled<Economy>(() => api("economy"), "economy");
  const charts = useMemo(() => {
    if (!data) return [];
    const get = (name: string) => data.series.find((s) => s.country === country && s.name === name);
    const line = (name: string, label: string, i: number) => { const s = get(name); return s && { name: label, color: colors.series[i], step: name.startsWith('policy'), points: s.points.map(([d, value]) => ({ time: stamp(d), value })) }; };
    const today = Math.floor(Date.now() / 86400000) * 86400, rate = line("policy rate (OPR)", "Policy rate", 0);
    if (rate?.points.length) rate.points.push({ time: today, value: rate.points.at(-1)!.value });
    const list: [string, string, (ReturnType<typeof line>)[], (v: number) => string][] = [
      ["Inflation", "How much prices rose in a year. Core leaves out food and energy, or the items that swing most.", [line("inflation", "All prices", 0), line("core inflation", "Core", 1)], (v) => percent(v, 1)],
      ["Policy rate (OPR)", "Bank Negara's interest rate. Higher rates tend to support the ringgit and weigh on shares.", [rate], (v) => percent(v, 2)],
      ["Unemployment", "People looking for work, out of everyone working or looking.", [line("unemployment", "Unemployment", 0)], (v) => percent(v, 1)],
      ["Economic growth", "Change from the same quarter a year before.", [line("economic growth", "Growth", 0)], (v) => percent(v, 1)],
      ["Exports and factory output", "Change from the same month a year before.", [line("export growth", "Exports", 0), line("factory output growth", "Factory output", 1)], (v) => percent(v, 1)],
      ["New jobs", "Jobs added in a month, in thousands.", [line("new jobs", "Jobs, thousands", 0)], (v) => compact(v)],
    ];
    return list.map(([title, about, lines, format]) => ({ title, about, lines: lines.filter((l): l is NonNullable<typeof l> => !!l), format })).filter((c) => c.lines.length);
  }, [data, country, colors]);
  const yields = useMemo(() => (["us_10y", "us_2y", "us_3m"] as const).map((k, i) => ({ name: { us_10y: "10 years", us_2y: "2 years", us_3m: "3 months" }[k], color: colors.series[i], points: (data?.yields ?? []).filter((y) => y[k] != null).map((y) => ({ time: stamp(y.day), value: y[k]! })) })), [data, colors]);
  if (!data) return <Wait error={error} retry={reload} />;
  const y = data.yields.at(-1), gap = y?.us_10y != null && y.us_2y != null ? y.us_10y - y.us_2y : null;
  return <div className="cards">
    <div className="full row between wrap"><Segmented label="Country" value={country} onChange={setCountry} options={[["Malaysia", "Malaysia"], ["US", "United States"]]} /><span className="muted">Months shown are the ones measured. They are published weeks later.</span></div>
    {charts.map((c) => <Card key={country + c.title} title={c.title} info={<Info about={c.title}>{c.about}</Info>}><TimeChart lines={c.lines} theme={theme} height={170} format={c.format} label={c.title} /></Card>)}
    <Card title="US interest rates" info={<Info about="US interest rates">What the US government pays to borrow. When 2 years pays more than 10 years, investors expect rates to fall, which has often come before a recession.</Info>}><TimeChart lines={yields} theme={theme} height={170} format={(v) => percent(v, 2)} label="US Treasury yields" />{gap !== null && <p className="muted">10 years pays {Math.abs(gap).toFixed(2)} points {gap >= 0 ? "more" : "less"} than 2 years.</p>}</Card>
    <Card className="full" title="What big traders bet on" info={<Info about="big traders' bets">Large speculators' positions in US futures, against their own last three years. 100 is the most they have bet on a rise, 0 the most on a fall. Extremes can come before a turn, but can also last.</Info>}>
      <ul className="crowd">{data.futures.map((f) => <li key={f.name}><button type="button" disabled={!f.symbol} onClick={() => f.symbol && openChart(f.symbol)}>{f.name}</button><div><i style={{ left: `${f.crowding}%` }} className={f.crowding >= 85 || f.crowding <= 15 ? "far" : ""} /></div><b>{f.crowding.toFixed(0)}</b></li>)}</ul><p className="muted">Positions on {data.futures[0] && day(data.futures[0].day)}. Highlighted ones are near a three-year extreme.</p></Card>
  </div>;
}

export default function Markets() {
  const s = useApp(), tab = s.marketTab;
  const body = tab === "world" ? <Overview /> : tab === "us" ? <Shares key="us" market="US" /> : tab === "bursa" ? <Shares key="my" market="Bursa Malaysia" /> : tab === "swings" ? <SwingList /> : <EconomyTab />;
  return <div className="markets"><div className="panel"><Tabs label="Markets" value={tab} onChange={(marketTab) => s.set({ marketTab })} options={[["world", "Overview"], ["us", "US shares"], ["bursa", "Bursa Malaysia"], ["swings", "Swings"], ["economy", "Economy"]]} /></div>
    <div className="markets-body">{tab === "world" ? body : <NeedsBrain what="Maps of whole markets and economic figures">{body}</NeedsBrain>}</div></div>;
}
