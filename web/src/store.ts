import { create } from "zustand";
import { api } from "./api";
import type { Account, Alert, AlertSpec, AiProvider, Backtest, Busy, CatalogItem, Cell, Figure, Grid, Layout, Level, MoomooStatus, Screen, Shape, ShapeKind, Strategy, Study, Trade } from "./types";

export type View = "markets" | "company" | "screener" | "chart" | "options" | "news" | "strategies" | "portfolio" | "alerts" | "accounts" | "journal" | "settings";
export type Mode = "none" | ShapeKind;
export const CHARTS: Record<Grid, number> = { "1": 1, "2": 2, "2r": 2, "3": 3, "4": 4 };
export const INTERVALS = [["1m", "1m"], ["5m", "5m"], ["15m", "15m"], ["30m", "30m"], ["1h", "1h"], ["1d", "Day"], ["1wk", "Week"]] as const;

const saved = <T,>(key: string, fallback: T): T => {
  try { const v = localStorage.getItem(key); return v === null ? fallback : JSON.parse(v); } catch { return fallback; }
};
const keep = (key: string, v: unknown) => localStorage.setItem(key, JSON.stringify(v));

/** Drawings as versions up to 1.0.21 kept them. */
interface OldDrawings { levels?: Level[]; trends?: { t1: number; p1: number; t2: number; p2: number }[] }
const upgrade = (d: OldDrawings | Shape[]): Shape[] => Array.isArray(d) ? d : [
  ...(d.levels ?? []).map((l, i): Shape => ({ id: `old-l${i}`, kind: "level", points: [{ t: 0, p: l.price }] })),
  ...(d.trends ?? []).map((l, i): Shape => ({ id: `old-t${i}`, kind: "trend", points: [{ t: l.t1, p: l.p1 }, { t: l.t2, p: l.p2 }] }))];

export interface Watched { symbol: string; name: string }
interface Toast { id: number; text: string; bad?: boolean; icon?: string }
interface State {
  view: View; theme: "dark" | "light"; safeColors: boolean; navOpen: boolean; watchOpen: boolean; side: "order" | "assistant"; sideOpen: boolean; cautionSeen: boolean;
  symbol: string; interval: string; studies: Study[]; mode: Mode;
  drawings: Record<string, Shape[]>; aiLevels: Record<string, Level[]>;
  /** The chart being worked on is `symbol`, `interval` and `studies`. The others are kept in `cells`. */
  grid: Grid; cells: Cell[]; cell: number; linked: boolean; bottomOpen: boolean; layouts: Layout[];
  shownTrades: { symbol: string; interval: string; name: string; trades: Trade[] } | null;
  accounts: Account[]; accountId: number | null; strategies: Strategy[]; strategyId: number | null; catalog: CatalogItem[]; ai: AiProvider[];
  backtests: Record<number, Backtest>; toasts: Toast[]; searchOpen: false | "open" | "add"; watch: Watched[] | null; ordersTurn: number; ideasTurn: number; notesTurn: number; newsTab: "highlights" | "ideas" | "notes" | "news" | "odds" | "money";
  moomoo: MoomooStatus | null; moomooTurn: number; brokerId: string | null; reviewing: number | null; reviewingStep: number | null; accountsTab: "sim" | "moomoo"; moomooTab: "positions" | "orders" | "app" | "runs" | "plans"; busy: Busy | null;
  marketTab: "world" | "us" | "bursa" | "swings" | "economy"; screen: Screen; figures: Figure[];
  pendingOrder: { symbol: string; side: "buy" | "sell"; stop: number | null; target: number | null; qty?: number } | null;
  pendingOption: { symbol: string; side: "buy" | "sell" } | null;
  alerts: Alert[] | null; alerting: { symbol: string; kind?: AlertSpec["kind"]; alert?: Alert } | null; unseen: number; eventsTurn: number;
  set: (p: Partial<State>) => void;
  toast: (text: string, bad?: boolean, icon?: string) => void;
  loadAccounts: () => Promise<void>; loadStrategies: () => Promise<void>; loadAi: () => Promise<void>; loadMoomoo: () => Promise<void>; loadWatch: () => Promise<void>; loadAlerts: () => Promise<void>; loadBusy: () => Promise<void>;
  addWatch: (w: Watched) => Promise<void>; addAll: (items: Watched[]) => Promise<void>; removeWatch: (symbol: string) => Promise<void>;
  draw: (symbol: string, d: Shape[]) => void;
  cellAt: (i: number) => Cell; pickCell: (i: number) => void; setCell: (i: number, c: Partial<Cell>) => void; setGrid: (g: Grid) => void; saveLayout: (name: string) => void; openLayout: (l: Layout) => void;
}
const PERSIST = ["view", "safeColors", "navOpen", "watchOpen", "side", "sideOpen", "cautionSeen", "symbol", "interval", "studies", "accountId", "drawings", "grid", "cells", "cell", "linked", "bottomOpen", "layouts", "marketTab", "screen"] as const;

export const useApp = create<State>((set, get) => ({
  view: saved("view", "chart"), theme: (localStorage.getItem("theme") as "dark") || "dark", safeColors: saved("safeColors", false),
  navOpen: saved("navOpen", true), watchOpen: saved("watchOpen", true), side: saved("side", "assistant"), sideOpen: saved("sideOpen", true), cautionSeen: saved("cautionSeen", false),
  symbol: saved("symbol", "DEMO:TREND"), interval: saved("interval", "1d"), mode: "none",
  studies: saved("studies", [{ name: "ema", params: { length: 20, source: "close" } }, { name: "rsi", params: { length: 14, source: "close" } }]),
  drawings: Object.fromEntries(Object.entries(saved<Record<string, OldDrawings | Shape[]>>("drawings", {})).map(([k, v]) => [k, upgrade(v)])),
  grid: saved("grid", "1"), cells: saved("cells", []), cell: saved("cell", 0), linked: saved("linked", false), bottomOpen: saved("bottomOpen", true), layouts: saved("layouts", []), aiLevels: {}, shownTrades: null,
  accounts: [], accountId: saved("accountId", null), strategies: [], strategyId: null, catalog: [], ai: [], backtests: {}, toasts: [], searchOpen: false, watch: null, ordersTurn: 0, ideasTurn: 0, notesTurn: 0, newsTab: "highlights", pendingOrder: null,
  marketTab: saved("marketTab", "world"), figures: [],
  screen: saved("screen", { market: "US", sector: "", shariah: false, all_shares: false, rules: [{ field: "revenue_growth", side: "min", value: 10 }, { field: "net_margin", side: "min", value: 10 }, { field: "pe", side: "max", value: 25 }] }),
  moomoo: null, moomooTurn: 0, brokerId: null, reviewing: null, reviewingStep: null, accountsTab: "sim", moomooTab: "positions", busy: null,
  pendingOption: null, alerts: null, alerting: null, unseen: 0, eventsTurn: 0,
  set: (p) => {
    set(p);
    for (const k of PERSIST) if (k in p) keep(k, p[k]);
    if (p.theme) { localStorage.setItem("theme", p.theme); document.documentElement.dataset.theme = p.theme; }
  },
  toast: (text, bad, icon) => {
    const id = Date.now() + Math.random();
    set({ toasts: [...get().toasts, { id, text, bad, icon }] });
    setTimeout(() => set({ toasts: get().toasts.filter((t) => t.id !== id) }), bad || icon ? 8000 : 4000);
  },
  loadAccounts: async () => {
    const accounts = await api<Account[]>("accounts");
    const id = get().accountId;
    set({ accounts, ordersTurn: get().ordersTurn + 1 });
    if (!accounts.some((a) => a.id === id)) get().set({ accountId: accounts[0]?.id ?? null });
  },
  loadStrategies: async () => set({ strategies: await api("strategies") }),
  loadAi: async () => set({ ai: await api("ai") }),
  loadMoomoo: async () => { get().loadBusy().catch(() => {}); set({ moomoo: await api("moomoo"), moomooTurn: get().moomooTurn + 1 }); },
  loadBusy: async () => set({ busy: await api("busy") }),
  loadAlerts: async () => set({ alerts: await api("alerts") }),
  loadWatch: async () => set({ watch: await api("watchlist") }),
  addWatch: async (w) => { set({ watch: await api("watchlist", "PUT", w) }); get().toast(`${w.symbol} added to your watchlist`); },
  addAll: async (items) => { set({ watch: await api("watchlist", "POST", { items }) }); get().toast(`${items.length} added to your watchlist`); },
  removeWatch: async (symbol) => set({ watch: await api(`watchlist?symbol=${encodeURIComponent(symbol)}`, "DELETE") }),
  draw: (symbol, d) => get().set({ drawings: { ...get().drawings, [symbol]: d } }),
  cellAt: (i) => {
    const s = get(), now = { symbol: s.symbol, interval: s.interval, studies: s.studies }, c = i === s.cell ? now : s.cells[i] ?? { ...now, interval: ["1d", "1h", "1wk", "15m"][i] };
    return s.linked ? { ...c, symbol: s.symbol } : c;
  },
  pickCell: (i) => { const s = get(); if (i !== s.cell) s.set({ cells: [0, 1, 2, 3].map(s.cellAt), cell: i, ...s.cellAt(i) }); },
  setCell: (i, c) => { const s = get(); if (i === s.cell) s.set(c); else s.set({ cells: [0, 1, 2, 3].map((n) => (n === i ? { ...s.cellAt(n), ...c } : s.cellAt(n))) }); },
  setGrid: (grid) => {
    const s = get(), all = [0, 1, 2, 3].map(s.cellAt), gone = s.cell >= CHARTS[grid]; // the chart being worked on always stays
    if (gone) { all.splice(s.cell, 1); all.unshift(s.cellAt(s.cell)); }
    s.set({ grid, cells: all, cell: gone ? 0 : s.cell });
  },
  saveLayout: (name) => {
    const s = get(), l: Layout = { name, grid: s.grid, cells: [0, 1, 2, 3].slice(0, CHARTS[s.grid]).map(s.cellAt), active: s.cell, linked: s.linked, watchOpen: s.watchOpen, sideOpen: s.sideOpen, bottomOpen: s.bottomOpen };
    s.set({ layouts: s.layouts.some((x) => x.name === name) ? s.layouts.map((x) => (x.name === name ? l : x)) : [...s.layouts, l] });
  },
  openLayout: ({ name: _, active, ...l }) => get().set({ ...l, cell: active, ...l.cells[active], mode: "none" }),
}));

/** Runs an action and shows its error as a message instead of failing silently. */
export async function attempt<T>(fn: () => Promise<T>, done?: string): Promise<T | undefined> {
  const { toast } = useApp.getState();
  try { const r = await fn(); if (done) toast(done); return r; } catch (e) { toast((e as Error).message, true); }
}
