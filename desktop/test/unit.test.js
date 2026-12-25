const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const { EventEmitter } = require("node:events");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { test } = require("node:test");
const { path7za } = require("7zip-bin");
const { bringOver, findData } = require("../src/data");
const { Notices, answerOrder } = require("../src/notices");
const { download, unpack } = require("../src/opend");
const { Updates } = require("../src/updates");

const temp = () => fs.mkdtempSync(path.join(os.tmpdir(), "trader-test-"));
const DB = "SQLite format 3\0 old accounts";

test("old data is found in the Trader folder or its data folder, and nowhere else", () => {
  const old = temp(), data = path.join(old, "data");
  assert.equal(findData(old), null);
  fs.mkdirSync(data);
  fs.writeFileSync(path.join(data, "trader.db"), "not a database");
  assert.equal(findData(old), null);
  fs.writeFileSync(path.join(data, "trader.db"), DB);
  assert.equal(findData(old), data);
  assert.equal(findData(data), data);
});

test("bringing data over keeps the old folder and a copy of what was replaced", () => {
  const from = temp(), dataDir = path.join(temp(), "data");
  fs.writeFileSync(path.join(from, "trader.db"), DB);
  fs.mkdirSync(dataDir);
  fs.writeFileSync(path.join(dataDir, "trader.db"), "current");
  fs.writeFileSync(path.join(dataDir, "trader.db-wal"), "current"); // must not be applied to the database that comes in
  const kept = bringOver(from, dataDir);
  assert.deepEqual(fs.readdirSync(dataDir), ["trader.db"]);
  assert.equal(fs.readFileSync(path.join(dataDir, "trader.db"), "utf8"), DB);
  assert.equal(fs.readFileSync(path.join(kept, "trader.db"), "utf8"), "current");
  assert.ok(fs.existsSync(path.join(from, "trader.db")));
  assert.throws(() => bringOver(dataDir, dataDir), /already uses/);
});

test("the OpenD installer comes out of Moomoo's archive without its folders", async () => {
  const src = temp(), out = temp(), inner = path.join(src, "moomoo_OpenD_1_Windows", "moomoo_OpenD-GUI_1_Windows");
  fs.mkdirSync(inner, { recursive: true });
  fs.writeFileSync(path.join(inner, "moomoo_OpenD-GUI_1_Windows.exe"), "installer");
  fs.writeFileSync(path.join(src, "moomoo_OpenD_1_Windows", "OpenD.exe"), "command line version");
  if (process.platform !== "win32") fs.chmodSync(path7za, 0o755);
  const archive = path.join(src, "o.7z");
  execFileSync(path7za, ["a", archive, "moomoo_OpenD_1_Windows"], { cwd: src });
  assert.equal(await unpack(path7za, archive, out), path.join(out, "moomoo_OpenD-GUI_1_Windows.exe"));
  assert.equal(fs.readdirSync(out).length, 1);
  fs.writeFileSync(path.join(src, "bad.7z"), "nonsense");
  await assert.rejects(unpack(path7za, path.join(src, "bad.7z"), temp()), /couldn't be opened/);
});

test("a web page or a cut-off download isn't taken for OpenD", async () => {
  const to = path.join(temp(), "o.7z"), seen = [], go = (body, headers) => download(async () => new Response(body, { headers }), to, (p) => seen.push(p), new AbortController().signal);
  await go("12345", { "content-length": "5" });
  assert.equal(fs.readFileSync(to, "utf8"), "12345");
  assert.equal(seen.at(-1), 100);
  await assert.rejects(go("<html>", { "content-type": "text/html; charset=utf-8" }), /browser instead/);
  await assert.rejects(go("123", { "content-length": "5" }), /cut off/);
});

test("an update is only downloaded when asked", async () => {
  const updater = Object.assign(new EventEmitter(), { asked: 0, checkForUpdates: async () => updater.emit("update-available", { version: "2.0.0" }), downloadUpdate: async () => { updater.asked++; updater.emit("update-downloaded", { version: "2.0.0" }); } });
  const u = new Updates({ updater, changed: () => {} });
  assert.equal(updater.autoDownload, false);
  assert.deepEqual(await u.check(), { state: "available", version: "2.0.0" });
  assert.equal(updater.asked, 0);
  assert.deepEqual(await u.download(), { state: "ready", version: "2.0.0" });
  assert.equal((await u.check()).state, "ready"); // a later check doesn't forget the download
});

test("alerts become notifications once, unless Trader is already in front of you", async () => {
  let kept, inUse = false, answer = { latest: 7, events: [] };
  const shown = [], asked = [];
  const notices = new Notices({ look: async (after) => { asked.push(after); return answer; }, last: () => kept, keep: (id) => { kept = id; }, inUse: () => inUse, show: (title, _text, event) => shown.push([title, event.symbol]) });
  await notices.once(); // the first look only notes where to start
  answer = { latest: 8, events: [{ title: "AAPL is above 110", text: "", kind: "price", symbol: "AAPL" }] };
  await notices.once();
  await notices.once();
  assert.deepEqual(shown, [["AAPL is above 110", "AAPL"]]);
  inUse = true;
  answer = { ...answer, latest: 9 };
  await notices.once();
  inUse = false;
  answer = { latest: 15, events: Array.from({ length: 6 }, (_, i) => ({ title: `N${i}`, text: "", kind: "news", symbol: null })) };
  await notices.once();
  assert.deepEqual(shown.slice(1).map(([t]) => t), ["N0", "N1", "N2", "N3", "2 more alerts"]);
  assert.deepEqual(asked, [undefined, 7, 8, 8, 9]);
});

test("an order is approved or dismissed from its notification", async () => {
  const asked = [], reply = (status, body) => async (url, options) => { asked.push([url, options.method, options.headers.Origin]); return { ok: status === 200, json: async () => body }; };
  const bought = { status: "filled", side: "buy", qty: 9, filled: 9, symbol: "AAPL", fill_price: 110.5, label: "Moomoo Paper Trading, US" };
  assert.deepEqual(await answerOrder("http://127.0.0.1:1", 5, true, reply(200, bought)), { title: "Bought 9 AAPL", text: "At 110.5. Moomoo Paper Trading, US.", review: false });
  assert.equal(await answerOrder("http://127.0.0.1:1", 5, false, reply(200, {})), null);
  assert.deepEqual(asked, [["http://127.0.0.1:1/api/moomoo/tickets/5/approve", "POST", "http://127.0.0.1:1"], ["http://127.0.0.1:1/api/moomoo/tickets/5/dismiss", "POST", "http://127.0.0.1:1"]]);
  assert.deepEqual(await answerOrder("x", 5, true, reply(400, { error: "The price moved" })), { title: "Not sent", text: "The price moved", review: true });
  assert.match((await answerOrder("x", 5, true, async () => { throw new Error("gone"); })).text, /whether the order was sent/);
  assert.match((await answerOrder("x", 5, true, reply(200, { ...bought, status: "unclear", message: "No answer" }))).title, /didn't confirm/);
});
