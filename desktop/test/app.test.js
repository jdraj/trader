// Drives the real desktop app. Runs it from source, or the installed copy named in TRADER_EXE.
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { _electron } = require("playwright");

const exe = process.env.TRADER_EXE, shots = path.join(__dirname, "..", "release", "screenshots");
const start = async (userData) => {
  const app = await _electron.launch({ ...(exe ? { executablePath: exe, args: [] } : { args: [path.join(__dirname, ".."), "--no-sandbox"] }), timeout: 120000, env: { ...process.env, TRADER_USER_DATA: userData } });
  const page = await app.firstWindow();
  page.setDefaultTimeout(60000);
  await page.waitForURL(/127\.0\.0\.1/, { timeout: 120000 });
  return { app, page };
};
const shot = (page, name) => page.screenshot({ path: path.join(shots, `${name}.png`) });
const call = (page, method, url, body) => page.evaluate(async ([method, url, body]) => {
  const r = await fetch(url, { method, headers: { "Content-Type": "application/json" }, body: body && JSON.stringify(body) });
  return { status: r.status, data: await r.json() };
}, [method, `/api/${url}`, body]);
/** Answers the next system dialog, because a test can't click it. */
const answer = (app, kind, value) => app.evaluate(({ dialog }, [kind, value]) => { dialog[kind] = async (...a) => { globalThis.asked = a.at(-1); return value; }; }, [kind, value]);
const alive = (url) => fetch(url).then(() => true, () => false);

async function main() {
  fs.mkdirSync(shots, { recursive: true });
  const old = fs.mkdtempSync(path.join(os.tmpdir(), "trader-old-")), home = fs.mkdtempSync(path.join(os.tmpdir(), "trader-new-"));

  // A first copy, whose data is brought over to the second one below.
  let { app, page } = await start(old);
  await page.getByRole("button", { name: "Start fresh" }).click();
  await page.getByRole("dialog").waitFor({ state: "detached" });
  await page.locator("canvas").first().waitFor();
  const address = new URL(page.url()).origin;
  assert.equal((await call(page, "POST", "accounts", { name: "Older account", currency: "USD", cash: 5000 })).status, 200);
  const chart = await call(page, "POST", "chart", { symbol: "DEMO:TREND", interval: "1d" });
  assert.ok(chart.data.times.length > 100, "the chart has prices");
  const made = await call(page, "POST", "strategies", { name: "Python", spec: { kind: "python", code: "def signals(df, ta):\n    return ta.crosses_above(df.close, ta.sma(df, 20)), ta.crosses_below(df.close, ta.sma(df, 20))\n" } });
  assert.equal(made.status, 200, JSON.stringify(made.data));
  const test = await call(page, "POST", "backtest", { strategy_id: made.data.id, symbol: "DEMO:TREND", interval: "1d" });
  assert.equal(test.status, 200, JSON.stringify(test.data)); // the strategy runs in its own Python process
  await shot(page, "chart");
  const watchlist = page.getByRole("complementary", { name: "Watchlist" });
  for (const width of [700, 900, 1100, 1440]) { // the list and its button stay reachable at every window size
    await app.evaluate(({ BrowserWindow }, w) => BrowserWindow.getAllWindows()[0].setSize(w, 900), width);
    await watchlist.getByRole("button", { name: "Add" }).waitFor();
    await shot(page, `width-${width}`);
  }
  await watchlist.getByRole("button", { name: "Add" }).click();
  await page.getByRole("button", { name: "Forex", exact: true }).click();
  await page.getByRole("option", { name: /EURUSD=X/ }).waitFor();
  await shot(page, "lists");
  await page.getByRole("button", { name: /^Add the other/ }).click();
  await page.getByRole("complementary", { name: "Watchlist" }).getByText("EURUSD=X").waitFor();
  await page.getByLabel("Search symbols").fill("demo:ch");
  await page.getByLabel("Search symbols").press("Enter");
  await page.getByRole("complementary", { name: "Watchlist" }).getByText("DEMO:CHOP").waitFor();
  await shot(page, "add");
  await page.getByRole("button", { name: "Close" }).click();
  const menu = page.getByRole("navigation").first();
  for (const [name, seen] of [["Markets", page.getByRole("tab", { name: "Overview" })], ["Screener", page.getByRole("heading", { name: "Connect the Brain first" })], ["Company", page.getByRole("main")]]) {
    await menu.getByRole("button", { name, exact: true }).click();
    await seen.first().waitFor();
    await page.waitForTimeout(500);
    await shot(page, name.toLowerCase());
  }
  await menu.getByRole("button", { name: "Chart", exact: true }).click();
  await page.locator("canvas").first().waitFor();
  // Needs Yahoo, which can be down, so it is only reported.
  const live = await call(page, "GET", "search?q=maybank"), prices = await call(page, "POST", "chart", { symbol: "1155.KL", interval: "1d" });
  console.log(`    live search: ${live.data[0]?.symbol ?? JSON.stringify(live.data)}, live prices: ${prices.data.close?.at(-1) ?? JSON.stringify(prices.data)}`);
  console.log("ok  charts and Python strategies work");

  // Closing the window keeps the server and alerts going, and an alert that goes off is passed on.
  const now = (await call(page, "POST", "live", { symbols: ["DEMO:WILD"] })).data["DEMO:WILD"].price;
  for (const [side, value] of [["above", now * 1.000005], ["below", now * 0.999995]]) await call(page, "POST", "alerts", { symbol: "DEMO:WILD", spec: { kind: "price", side, value } }); // one side may be reached already, and is then refused
  await menu.getByRole("button", { name: "Alerts" }).click();
  await page.getByText(/^DEMO:WILD goes/).first().waitFor();
  const hide = () => app.evaluate(({ BrowserWindow }) => { const w = BrowserWindow.getAllWindows()[0]; w.close(); return w.isDestroyed() || w.isVisible(); });
  assert.equal(await hide(), false, "closing hides the window");
  const told = () => JSON.parse(fs.readFileSync(path.join(old, "desktop.json"), "utf8")).lastNotice > 0;
  for (let i = 0; i < 240 && !told(); i++) // the made-up price can stand still for a while, the wild one for up to four minutes but hardly ever over one
    await new Promise((r) => setTimeout(r, 1000));
  assert.ok(told(), "the alert went off with the window closed");
  await app.evaluate(({ app, BrowserWindow }) => { app.emit("second-instance"); return BrowserWindow.getAllWindows()[0].isVisible(); }).then((seen) => assert.ok(seen, "opening Trader again shows the window"));
  await page.getByText(/^DEMO:WILD (is|went) /).first().waitFor();
  await shot(page, "alerts");
  await page.evaluate(() => window.desktop.background.set({ keep: false }));
  console.log("ok  alerts work with the window closed");

  // Closing asks first when a strategy is running.
  const account = (await call(page, "GET", "accounts")).data[0].id;
  assert.equal((await call(page, "POST", "automations", { strategy_id: made.data.id, account_id: account, symbol: "DEMO:TREND", interval: "1d" })).status, 200);
  await answer(app, "showMessageBox", { response: 1 });
  await app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].close());
  await page.waitForTimeout(1500);
  assert.match((await app.evaluate(() => globalThis.asked)).detail, /strategy is trading/);
  assert.ok(await alive(address), "still open after choosing Keep open");
  await answer(app, "showMessageBox", { response: 0 });
  const gone = app.waitForEvent("close");
  await app.evaluate(({ BrowserWindow }) => { setTimeout(() => BrowserWindow.getAllWindows()[0].close(), 50); });
  await gone;
  assert.equal(await alive(address), false, "the server stops with the window");
  console.log("ok  closing warns, then stops everything");

  ({ app, page } = await start(home));
  await shot(page, "welcome");
  await answer(app, "showOpenDialog", { canceled: false, filePaths: [old] });
  await page.getByRole("button", { name: "Bring over my data" }).click();
  await page.waitForFunction(() => fetch("/api/accounts").then((r) => r.json()).then((a) => a.some((x) => x.name === "Older account"), () => false));
  await page.getByRole("dialog").waitFor({ state: "detached" }); // the page reloads and doesn't ask again
  await page.locator("canvas").first().waitFor();
  console.log("ok  data from an older copy comes over");

  // The strategy that came over is running again. The button is for real money only, so it leaves the simulation alone.
  const stop = page.getByRole("button", { name: "Stop everything" });
  assert.equal((await call(page, "GET", "busy")).data.automations, 1);
  assert.equal(await stop.count(), 0);
  assert.equal((await call(page, "PUT", "moomoo", { real: true })).status, 200);
  await stop.click();
  await page.getByRole("dialog").getByRole("button", { name: "Stop everything" }).click();
  await page.getByText(/^No real-money strategies or orders/).waitFor();
  assert.equal((await call(page, "GET", "busy")).data.automations, 1);
  assert.equal((await call(page, "PUT", "moomoo", { real: false })).status, 200);
  await stop.waitFor({ state: "detached" });
  console.log("ok  the stop button is for real money only");

  // Notes become a PDF. The notes are made up, because real ones need an AI key.
  const note = (id, view) => ({ key: `N${id}`, symbol: `N${id}`, name: `Company ${id}`, view, since: 1.79e9, last: 11, change: 10, currency: "USD", notes: [{ id, view, reason: "Orders rose. ".repeat(60), created: 1.79e9, evidence: [{ title: "A story", url: "https://example.com/" }] }] });
  await page.route("**/api/notes", (r) => r.fulfill({ json: { items: Array.from({ length: 30 }, (_, i) => note(i, i ? "watch" : "good")), averages: { good: 10, avoid: null, watch: 10 } } }));
  await page.getByRole("navigation").first().getByRole("button", { name: "Ideas and news" }).click();
  await page.getByRole("tab", { name: "Notes", exact: true }).click();
  await app.evaluate(({ shell }) => { shell.openPath = async (file) => { globalThis.opened = file; return ""; }; });
  const pages = async (name, choose) => {
    const filePath = path.join(home, name);
    await answer(app, "showSaveDialog", { canceled: false, filePath });
    await page.getByRole("button", { name: "Save as PDF" }).click();
    await choose(page.getByRole("dialog"));
    await page.getByRole("dialog").getByRole("button", { name: /^Save \d/ }).click();
    await page.getByText(`Saved as ${name}`).waitFor();
    await page.getByRole("dialog").waitFor({ state: "detached" });
    assert.equal(await app.evaluate(() => globalThis.opened), filePath);
    const pdf = fs.readFileSync(filePath, "latin1");
    assert.ok(pdf.startsWith("%PDF-"));
    return pdf.match(/\/Type\s*\/Page\b/g).length;
  };
  assert.ok(await pages("all.pdf", () => shot(page, "notes-pdf")) > 3, "long notes run over several pages");
  assert.equal(await pages("one.pdf", async (d) => { await d.getByRole("button", { name: "None" }).click(); await d.getByLabel(/^Company 7 /).check(); }), 1);
  console.log("ok  notes are saved as a PDF");

  await page.getByRole("button", { name: "Settings", exact: true }).click();
  await page.getByText(/^Trader \d+\.\d+\.\d+$/).waitFor();
  if (process.platform === "win32") await page.getByRole("button", { name: "Download and install OpenD" }).waitFor();
  await page.waitForTimeout(500);
  await page.evaluate(() => document.querySelector(".moomoo-setup").scrollIntoView());
  await shot(page, "settings");
  await page.evaluate(() => window.desktop.background.set({ keep: false }));
  const status = await call(page, "PUT", "moomoo", { on: true });
  assert.match(status.data.message, /OpenD isn't running/);
  await answer(app, "showMessageBox", { response: 0 });
  const last = app.waitForEvent("close");
  await app.evaluate(({ BrowserWindow }) => { setTimeout(() => BrowserWindow.getAllWindows()[0].close(), 50); });
  await last;
  if (exe) assert.doesNotMatch(execFileSync("tasklist", { encoding: "utf8" }), /Trader\.exe/);
  console.log("ok  settings show the version and Moomoo setup");
}

main().catch((e) => { console.error(e); process.exit(1); });
