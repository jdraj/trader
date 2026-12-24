import { useEffect, useState } from "react";
import { api, usePolled } from "../api";
import { price, signedPercent, tone } from "../format";
import { useTick } from "../live";
import { useApp } from "../store";
import type { World, WorldItem } from "../types";

const SHOWN = ["^KLSE", "^GSPC", "^IXIC", "MYR=X", "GC=F", "BTC-USD"];
function Item({ i }: { i: WorldItem }) {
  const t = useTick(i.symbol), now = t?.price ?? i.price, moved = t?.change_percent ?? i.change_percent;
  return <button type="button" onClick={() => useApp.getState().set({ symbol: i.symbol, interval: "1d", view: "chart" })}>{i.name.split(",")[0]}<b className={tone(moved)}>{price(now)}</b><span className={tone(moved)}>{signedPercent(moved)}</span></button>;
}
/** A line of prices at the bottom of every page. */
export function Strip() {
  const { data } = usePolled<World>(() => api("world"), "strip", 60000), [now, setNow] = useState(new Date());
  useEffect(() => { const t = setInterval(() => setNow(new Date()), 10000); return () => clearInterval(t); }, []);
  const all = data?.groups.flatMap((g) => g.items) ?? [];
  return <footer className="strip" aria-label="Market prices">{SHOWN.map((x) => all.find((i) => i.symbol === x)).map((i) => i && <Item key={i.symbol} i={i} />)}
    <time>{now.toLocaleString("en-GB", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}</time></footer>;
}
