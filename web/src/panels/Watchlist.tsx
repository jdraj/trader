import { useEffect, useState } from "react";
import { api, usePolled } from "../api";
import { Sparkline } from "../charts/viz";
import { useTick } from "../live";
import { price, signedPercent, tone } from "../format";
import { attempt, useApp, type Watched } from "../store";
import { Button, Icon } from "../ui";

interface Quote { price: number; change_percent: number | null; spark: number[] }

function Row({ item, index, onRemove }: { item: Watched; index: number; onRemove: () => void }) {
  const { symbol, set } = useApp();
  const [ready, setReady] = useState(index < 3);
  useEffect(() => { const t = setTimeout(() => setReady(true), index * 250); return () => clearTimeout(t); }, []); // spread the first downloads out
  const { data: q, error } = usePolled<Quote | null>((s) => (ready ? api(`quote?symbol=${encodeURIComponent(item.symbol)}`, "GET", undefined, s) : Promise.resolve(null)), `${item.symbol}|${ready}`, 60000);
  const t = useTick(item.symbol), now = t?.price ?? q?.price, moved = t?.change_percent ?? q?.change_percent ?? null;
  return (
    <li className={symbol === item.symbol ? "on" : ""}>
      <button type="button" className="watch-row" onClick={() => set({ symbol: item.symbol })} title={error ?? item.name}>
        <span className="names"><b>{item.symbol}</b><small>{item.name}</small></span>
        {q ? <><Sparkline values={q.spark} up={(moved ?? 0) >= 0} /><span className="nums"><b key={now} className={t ? "ticked" : ""}>{price(now)}</b><small className={tone(moved)}>{signedPercent(moved)}</small></span></> : <small className="muted">{error ? "No data" : ""}</small>}
      </button>
      <button type="button" className="remove" aria-label={`Remove ${item.symbol} from watchlist`} onClick={onRemove}><Icon name="close" size={12} /></button>
    </li>
  );
}
export function Watchlist() {
  const { watch, loadWatch, removeWatch, set } = useApp();
  useEffect(() => { attempt(loadWatch); }, []);
  return (
    <aside className="watchlist panel" aria-label="Watchlist"><header><h2>Watchlist</h2>
      <Button small icon="plus" onClick={() => set({ searchOpen: "add" })}>Add</Button></header>
      <ul>{watch?.map((x, i) => <Row key={x.symbol} item={x} index={i} onRemove={() => attempt(() => removeWatch(x.symbol))} />)}</ul>
      {watch?.length === 0 && <p className="empty">Click Add to follow a stock, currency or coin.</p>}
    </aside>
  );
}
