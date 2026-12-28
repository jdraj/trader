import { lazy, Suspense, useEffect } from "react";
import { api } from "./api";
import { desktop, UpdateSign, Welcome } from "./desktop";
import { AlertEditor, openEvent, useAlertNews } from "./panels/Alerts";
import { ReviewOrder } from "./panels/Moomoo";
import { ReviewStep } from "./panels/Plans";
import { StopEverything } from "./panels/Runs";
import { SymbolSearch } from "./panels/SymbolSearch";
import { attempt, useApp, type View } from "./store";
import { Button, Icon } from "./ui";
import ChartView from "./views/ChartView";
import { Strip } from "./panels/Strip";
import Accounts from "./views/Accounts";
import Alerts from "./views/Alerts";
import News from "./views/News";
import Settings from "./views/Settings";

const Strategies = lazy(() => import("./views/Strategies"));
const Research = { markets: lazy(() => import("./views/Markets")), company: lazy(() => import("./views/Company")), screener: lazy(() => import("./views/Screener")) };
const Options = lazy(() => import("./views/Options"));
const Journal = lazy(() => import("./views/Journal"));
const Portfolio = lazy(() => import("./views/Portfolio"));
const NAV: [View, string][] = [["markets", "Markets"], ["chart", "Chart"], ["options", "Options"], ["company", "Company"], ["screener", "Screener"], ["news", "Ideas and news"], ["strategies", "Strategies"], ["portfolio", "Portfolio"], ["alerts", "Alerts"], ["accounts", "Accounts"], ["journal", "Journal"], ["settings", "Settings"]];

const Logo = () => (
  <svg width="30" height="30" viewBox="0 0 32 32" aria-hidden="true"><path d="M10 5v22M22 5v22" stroke="currentColor" strokeWidth="2" strokeLinecap="round" /><rect x="6.5" y="12" width="7" height="10" rx="2" fill="currentColor" /><rect x="18.5" y="9" width="7" height="10" rx="2" fill="var(--accent)" /></svg>
);

export default function App() {
  const s = useApp();
  useAlertNews();
  useEffect(() => desktop?.onNotice(openEvent), []);
  useEffect(() => desktop?.onOrders(() => attempt(useApp.getState().loadMoomoo)), []);
  useEffect(() => {
    attempt(async () => { await Promise.all([s.loadAccounts(), s.loadStrategies(), s.loadAi(), s.loadMoomoo(), s.loadWatch(), s.loadAlerts(), api("company/figures").then((figures) => s.set({ figures })), api("indicators").then((catalog) => s.set({ catalog }))]); });
    const timer = setInterval(() => !document.hidden && [useApp.getState().loadAccounts(), useApp.getState().loadBusy()].forEach((p) => p.catch(() => {})), 15000);
    const broker = setInterval(() => !document.hidden && useApp.getState().moomoo?.on && useApp.getState().loadMoomoo().catch(() => {}), 20000);
    const key = (e: KeyboardEvent) => { if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); useApp.getState().set({ searchOpen: "open" }); } };
    addEventListener("keydown", key);
    return () => { clearInterval(timer); clearInterval(broker); removeEventListener("keydown", key); };
  }, []);
  const Page = Research[s.view as "markets"];
  return (
    <div className={`shell ${s.navOpen ? "" : "folded"} ${s.safeColors ? "safe" : ""}`}>
      <nav className="side" aria-label="Main">
        <div className="brand"><Logo /><b>Trader</b></div>
        {NAV.map(([v, text]) => <button key={v} type="button" aria-label={text} aria-current={s.view === v ? "page" : undefined} onClick={() => s.set({ view: v })}><Icon name={v} size={20} /><span>{text}</span>{v === "alerts" && s.unseen > 0 && <i className="badge" aria-label={`${s.unseen} new`}>{s.unseen > 9 ? "9+" : s.unseen}</i>}</button>)}
        <div className="grow" />
        <UpdateSign />
        <button type="button" aria-label={s.theme === "dark" ? "Light mode" : "Dark mode"} onClick={() => s.set({ theme: s.theme === "dark" ? "light" : "dark" })}><Icon name={s.theme === "dark" ? "sun" : "moon"} size={20} /><span>{s.theme === "dark" ? "Light mode" : "Dark mode"}</span></button>
        <button type="button" aria-label={s.navOpen ? "Fold menu" : "Open menu"} aria-expanded={s.navOpen} onClick={() => s.set({ navOpen: !s.navOpen })}><Icon name="fold" size={20} /><span>{s.navOpen ? "Fold menu" : "Open menu"}</span></button>
      </nav>
      <header className="topbar"><button type="button" className="find" onClick={() => s.set({ searchOpen: "open" })}><Icon name="search" size={15} />Search<kbd>{/Mac/.test(navigator.platform) ? "⌘" : "Ctrl"} K</kbd></button><span className="grow" /><StopEverything />
        <Button small kind="primary" onClick={() => s.set({ view: "chart", side: "order", sideOpen: true })}>Trade</Button></header>
      <main>
        {!!s.moomoo?.waiting && !(s.view === "accounts" && s.accountsTab === "moomoo") && <div className="approval-band"><Icon name="accounts" size={18} /><span>{s.moomoo.waiting === 1 ? "A Moomoo order is" : `${s.moomoo.waiting} Moomoo orders are`} waiting for your approval</span><Button small kind="primary" onClick={() => s.set({ view: "accounts", accountsTab: "moomoo" })}>Review</Button></div>}
        {!!s.busy?.steps.length && <div className="approval-band"><Icon name="strategies" size={18} /><span>{s.busy.steps.length === 1 ? `A step of your plan for ${s.busy.steps[0].symbol} is` : `${s.busy.steps.length} steps of your plans are`} waiting for your approval</span><Button small kind="primary" onClick={() => s.set({ reviewingStep: s.busy!.steps[0].id })}>Review</Button></div>}
        {s.view === "chart" && <ChartView />}
        {(s.view === "markets" || s.view === "company" || s.view === "screener") && <Suspense fallback={<div className="loading"><span className="spinner" /></div>}><Page /></Suspense>}
        {s.view === "strategies" && <Suspense fallback={<div className="loading"><span className="spinner" /></div>}><Strategies /></Suspense>}
        {s.view === "options" && <Suspense fallback={<div className="loading"><span className="spinner" /></div>}><Options /></Suspense>}
        {s.view === "portfolio" && <Suspense fallback={<div className="loading"><span className="spinner" /></div>}><Portfolio /></Suspense>}
        {s.view === "news" && <News />}
        {s.view === "alerts" && <Alerts />}
        {s.view === "accounts" && <Accounts />}
        {s.view === "journal" && <Suspense fallback={<div className="loading"><span className="spinner" /></div>}><Journal /></Suspense>}
        {s.view === "settings" && <Settings />}
      </main>
      <Strip />
      {s.reviewing !== null && <ReviewOrder id={s.reviewing} />}
      {s.reviewingStep !== null && <ReviewStep key={s.reviewingStep} id={s.reviewingStep} />}
      {s.alerting && <AlertEditor />}
      <Welcome />
      {s.searchOpen && <SymbolSearch />}
      <div className="toasts" role="status" aria-live="polite">{s.toasts.map((t) => <div key={t.id} className={t.bad ? "bad" : ""}><Icon name={t.icon ?? (t.bad ? "warn" : "check")} size={16} />{t.text}
        <button type="button" aria-label="Dismiss" onClick={() => s.set({ toasts: s.toasts.filter((x) => x.id !== t.id) })}><Icon name="close" size={14} /></button></div>)}</div>
    </div>
  );
}
