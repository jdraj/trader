// Turns alerts that go off into notifications. They come from the server, so they work with the window closed.
const EVERY = 3000, MOST = 4;

class Notices {
  /** @param {{look: (after?: number) => Promise<{latest: number, events: object[]}>, last: () => number | undefined, keep: (id: number) => void, inUse: () => boolean, show: (title: string, text: string, event: object) => void}} options */
  constructor(options) {
    Object.assign(this, options);
    this.timer = null;
  }

  start() {
    this.stop();
    const run = async () => {
      await this.once().catch(() => {}); // the server is busy or restarting, so look again later
      if (this.timer === mine) this.timer = mine = setTimeout(run, EVERY);
    };
    let mine = this.timer = setTimeout(run, 0);
  }

  stop() { clearTimeout(this.timer); this.timer = null; }

  async once() {
    const before = this.last(), { latest, events } = await this.look(before);
    if (latest === before) return;
    this.keep(latest); // first, so that a problem below can't repeat them forever
    if (this.inUse()) return;
    for (const e of events.slice(0, MOST)) this.show(e.title, e.text, { kind: e.kind, symbol: e.symbol, ticket_id: e.ticket_id });
    if (events.length > MOST) this.show(`${events.length - MOST} more alerts`, "Open Trader to see them all.", { kind: "news", symbol: null, ticket_id: null });
  }
}

const shares = (t) => `${t.filled || t.qty} ${t.symbol}`;

/**
 * Approves or dismisses an order from the buttons on its notification. The server checks it again, just as for the dialog in the app.
 * Resolves with what to say next, or null.
 */
async function answerOrder(address, id, yes, request = fetch) {
  const url = `${address}/api/moomoo/tickets/${id}`;
  let r;
  try {
    const response = await request(`${url}/${yes ? "approve" : "dismiss"}`, { method: "POST", headers: { Origin: address }, signal: AbortSignal.timeout(90000) });
    r = await response.json();
    if (!response.ok) return { title: yes ? "Not sent" : "Not dismissed", text: r.error ?? "Something went wrong.", review: yes };
  } catch {
    return { title: "Trader didn't answer", text: "Open Trader to see whether the order was sent.", review: true };
  }
  if (!yes) return null;
  if (r.status === "filled") return { title: `${r.side === "buy" ? "Bought" : "Sold"} ${shares(r)}`, text: `At ${r.fill_price ?? r.price}. ${r.label}.${r.stop_state === "failed" ? " Its stop loss is NOT in place." : ""}`, review: r.stop_state === "failed" };
  if (r.status === "sent") return { title: `Sent to Moomoo: ${r.side} ${shares(r)}`, text: "You get a notification when it fills." };
  return { title: r.status === "unclear" ? "Moomoo didn't confirm the order" : "Moomoo didn't accept the order", text: r.message ?? "Open Trader to see more.", review: true };
}

module.exports = { Notices, answerOrder };
