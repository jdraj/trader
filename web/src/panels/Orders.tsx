import { api } from "../api";
import { money, price, qty, signedMoney, signedPercent, sourceName, tone, when } from "../format";
import { attempt, useApp } from "../store";
import type { Account, Order, Position } from "../types";
import { Button, Table } from "../ui";

const ROLE = { entry: "", stop: "Stop loss", target: "Take profit", close: "Close" };
export function Positions({ account, orders }: { account: Account; orders: Order[] }) {
  const s = useApp();
  const guard = (p: Position, role: string) => orders.find((o) => o.status === "open" && o.symbol === p.symbol && o.role === role)?.price;
  return <Table label="Open positions" rows={account.positions} id={(p) => p.symbol} empty="No open positions." columns={[
    { key: "symbol", title: "Symbol", cell: (p) => <button type="button" className="link" onClick={() => s.set({ symbol: p.symbol, view: "chart" })}>{p.symbol}</button>, sort: (p) => p.symbol },
    { key: "side", title: "Side", cell: (p) => (p.qty > 0 ? "Long" : "Short") },
    { key: "qty", title: "Quantity", num: true, cell: (p) => qty(Math.abs(p.qty)) },
    { key: "avg", title: "Entry", num: true, cell: (p) => price(p.avg_price) },
    { key: "last", title: "Last", num: true, cell: (p) => price(p.last_price) },
    { key: "stop", title: "Stop loss", num: true, cell: (p) => price(guard(p, "stop")) || <span className="muted">None</span> },
    { key: "target", title: "Take profit", num: true, cell: (p) => price(guard(p, "target")) || <span className="muted">None</span> },
    { key: "pnl", title: "Profit or loss", num: true, sort: (p) => p.unrealized, cell: (p) => <span className={tone(p.unrealized)}>{signedMoney(p.unrealized)} ({signedPercent((100 * p.unrealized) / Math.abs(p.qty * p.avg_price), 1)})</span> },
    { key: "act", title: "", cell: (p) => <Button small onClick={() => attempt(async () => { const o = await api<Order>(`accounts/${account.id}/close`, "POST", { symbol: p.symbol }); await s.loadAccounts(); s.toast(o.status === "filled" ? `Closed ${p.symbol} at ${price(o.fill_price)}` : "Closing order placed. It fills when new prices arrive."); })}>Close</Button> },
  ]} />;
}
export function Orders({ rows, open }: { rows: Order[]; open?: boolean }) {
  const s = useApp();
  return <Table label={open ? "Open orders" : "Order history"} rows={rows} id={(o) => o.id} empty={open ? "No open orders." : "Orders you place show up here."} columns={[
    { key: "time", title: "Time", cell: (o) => when(o.filled_at ?? o.created), sort: (o) => o.filled_at ?? o.created },
    { key: "symbol", title: "Symbol", cell: (o) => <button type="button" className="link" onClick={() => s.set({ symbol: o.symbol, view: "chart" })}>{o.symbol}</button>, sort: (o) => o.symbol },
    { key: "side", title: "Order", cell: (o) => `${o.side === "buy" ? "Buy" : "Sell"}, ${ROLE[o.role].toLowerCase() || o.type}` },
    { key: "qty", title: "Quantity", num: true, cell: (o) => qty(o.qty) },
    { key: "price", title: "Price", num: true, cell: (o) => price(o.fill_price ?? o.price) || "Market" },
    ...(open ? [] : [{ key: "pnl", title: "Result", num: true, sort: (o: Order) => o.realized ?? 0, cell: (o: Order) => (o.realized == null ? "" : <span className={tone(o.realized)}>{signedMoney(o.realized)}</span>) },
      { key: "fees", title: "Fees", num: true, cell: (o: Order) => (o.fees == null ? "" : money(o.fees)) }]),
    { key: "source", title: "Placed by", cell: (o) => sourceName(o.source) },
    { key: "status", title: open ? "" : "Status", cell: (o) => open ? <Button small onClick={() => attempt(async () => { await api(`orders/${o.id}`, "DELETE"); await s.loadAccounts(); }, "Order cancelled")}>Cancel</Button> : <span className={`chip ${o.status}`} title={o.reason ?? undefined}>{o.status[0].toUpperCase() + o.status.slice(1)}</span> },
  ]} />;
}
