import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { attempt, useApp } from "../store";
import { Button, Icon, Modal } from "../ui";

interface Hit { symbol: string; name: string; exchange: string; kind: string }
const START: Hit[] = [["SPY", "S&P 500 ETF", "US"], ["AAPL", "Apple", "US"], ["1155.KL", "Maybank", "Bursa Malaysia"], ["0700.HK", "Tencent", "Hong Kong"], ["BTC-USD", "Bitcoin", "Crypto"], ["MYR=X", "US dollar in ringgit", "Forex"], ["DEMO:TREND", "Demo, steady trend", "Demo"], ["DEMO:CHOP", "Demo, sideways", "Demo"], ["DEMO:WILD", "Demo, very volatile", "Demo"]]
  .map(([symbol, name, exchange]) => ({ symbol, name, exchange, kind: "" }));

export function SymbolSearch() {
  const { set, view, searchOpen, watch, loadWatch, addWatch, removeWatch } = useApp(), adding = searchOpen === "add";
  const [q, setQ] = useState(""), [hits, setHits] = useState<Hit[]>(START), [i, setI] = useState(0), [error, setError] = useState(""), [busy, setBusy] = useState(false);
  const waiting = useRef(false); // Enter was pressed before these results arrived
  const close = () => set({ searchOpen: false });
  const pick = (symbol: string) => { set({ symbol, view: view === "strategies" ? view : "chart", searchOpen: false }); };
  const listed = (symbol: string) => !!watch?.some((w) => w.symbol === symbol);
  /** Adds it and stays open, so several can be added in a row. A symbol typed by hand has to have prices. */
  const add = (h: Hit | undefined) => attempt(async () => {
    if (listed(h?.symbol ?? typed)) return;
    const name = h?.name ?? (await api("chart", "POST", { symbol: typed, interval: "1d" })).instrument.name;
    await addWatch({ symbol: h?.symbol ?? typed, name });
  });
  const choose = (h: Hit | undefined) => (adding ? add(h) : pick(h?.symbol ?? typed));
  useEffect(() => { if (!watch) attempt(loadWatch); }, []);
  const typed = q.trim().toUpperCase();
  useEffect(() => {
    setI(0); setError(""); waiting.current = false;
    if (!q.trim()) { setHits(START); setBusy(false); return; }
    const stop = new AbortController(); setBusy(true);
    const t = setTimeout(async () => {
      let found: Hit[] = [];
      try { found = await api<Hit[]>(`search?q=${encodeURIComponent(q)}`, "GET", undefined, stop.signal); }
      catch (e) { if (!stop.signal.aborted) setError((e as Error).message); }
      if (stop.signal.aborted) return;
      const exact = Math.max(0, found.findIndex((h) => h.symbol === typed));
      setHits(found); setI(exact); setBusy(false);
      if (waiting.current) { waiting.current = false; choose(found[exact]); }
    }, 250);
    return () => { clearTimeout(t); stop.abort(); };
  }, [q]);
  return (
    <Modal title={adding ? "Add to your watchlist" : "Find a symbol"} onClose={close}>
      <div className="search-box"><Icon name="search" /><input autoFocus value={q} placeholder="Company, symbol, currency or coin" aria-label="Search symbols" role="combobox" aria-expanded aria-controls="hits" aria-activedescendant={hits[i] && `hit-${i}`}
        onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => {
          if (e.key === "ArrowDown") { e.preventDefault(); setI(Math.min(i + 1, hits.length - 1)); }
          if (e.key === "ArrowUp") { e.preventDefault(); setI(Math.max(i - 1, 0)); }
          if (e.key === "Enter" && busy) waiting.current = true;
          else if (e.key === "Enter" && (hits[i] || typed)) choose(hits[i]);
        }} />{busy && <span className="spinner" />}</div>
      <ul className="hits" id="hits" role="listbox">{hits.map((h, n) => <li key={h.symbol} id={`hit-${n}`} role="option" aria-selected={n === i} onMouseEnter={() => setI(n)} onClick={() => choose(h)}><b>{h.symbol}</b><span>{h.name}</span><em>{h.exchange}</em><Button kind="ghost" small icon={listed(h.symbol) ? "check" : "plus"} aria-pressed={listed(h.symbol)} aria-label={`${h.symbol} on your watchlist`} title={listed(h.symbol) ? "Remove from watchlist" : "Add to watchlist"} onClick={(e) => { e.stopPropagation(); if (listed(h.symbol)) attempt(() => removeWatch(h.symbol)); else add(h); }} /></li>)}</ul>
      {!busy && q && !hits.length && <p className="muted">{error || "Nothing found."} Press Enter to {adding ? "add" : "open"} {typed} anyway. Bursa stocks end in .KL, Hong Kong in .HK.</p>}
    </Modal>
  );
}
