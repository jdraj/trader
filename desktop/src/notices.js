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
    for (const e of events.slice(0, MOST)) this.show(e.title, e.text, { kind: e.kind, symbol: e.symbol });
    if (events.length > MOST) this.show(`${events.length - MOST} more alerts`, "Open Trader to see them all.", { kind: "news", symbol: null });
  }
}

module.exports = { Notices };
