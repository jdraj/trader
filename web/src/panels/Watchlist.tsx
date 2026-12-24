import { useEffect, useState } from "react";
import { api, usePolled } from "../api";
import { Sparkline } from "../charts/viz";
import { price, signedPercent, tone } from "../format";
import { attempt, useApp } from "../store";
import { Button, Icon } from "../ui";

interface Item { symbol: string; name: string }
interface Quote { price: number; change_percent: number | null; spark: number[] }

function Row({ item, index, onRemove }: { item: Item; index: number; onRemove: () => void }) {
  const { symbol, set } = useApp();
  const [ready, setReady] = useState(index < 3);
  useEffect(() => { const t = setTimeout(() => setReady(true), index * 250); return () => clearTimeout(t); }, []); // spread the first downloads out
  const { data: q, error } = usePolled<Quote | null>((s) => (ready ? api(`quote?symbol=${encodeURIComponent(item.symbol)}`, "GET", undefined, s) : Promise.resolve(null)), `${item.symbol}|${ready}`, 60000);
  return (
    <li className={symbol === item.symbol ? "on" : ""}>
      <button type="button" className="watch-row" onClick={() => set({ symbol: item.symbol })} title={error ?? item.name}>
        <span className="names"><b>{item.symbol}</b><small>{item.name}</small></span>
        {q ? <><Sparkline values={q.spark} up={(q.spark.at(-1) ?? 0) >= q.spark[0]} /><span className="nums"><b>{price(q.price)}</b><small className={tone(q.change_percent)}>{signedPercent(q.change_percent)}</small></span></> : <small className="muted">{error ? "No data" : ""}</small>}
      </button>
      <button type="button" className="remove" aria-label={`Remove ${item.symbol} from watchlist`} onClick={onRemove}><Icon name="close" size={12} /></button>
    </li>
  );
}
export function Watchlist() {
  const { symbol } = useApp();
  const { data, reload } = usePolled<Item[]>(() => api("watchlist"), "watchlist");
  const has = data?.some((x) => x.symbol === symbol);
  return (
    <aside className="watchlist panel" aria-label="Watchlist"><header><h2>Watchlist</h2>
      {data && !has && <Button small icon="plus" onClick={() => attempt(async () => { await api("watchlist", "PUT", { symbol }); reload(); })}>Add {symbol}</Button>}</header>
      <ul>{data?.map((x, i) => <Row key={x.symbol} item={x} index={i} onRemove={() => attempt(async () => { await api(`watchlist?symbol=${encodeURIComponent(x.symbol)}`, "DELETE"); reload(); })} />)}</ul>
      {data?.length === 0 && <p className="empty">Search for a symbol, then add it here.</p>}
    </aside>
  );
}
