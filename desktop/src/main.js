// Trader's desktop window. It starts the Python server, shows its page, and handles updates and Moomoo's OpenD.
const { app, BrowserWindow, dialog, ipcMain, Menu, nativeImage, net, Notification, session, shell, Tray } = require("electron");
const fs = require("node:fs");
const path = require("node:path");
const { bringOver, findData } = require("./data");
const { OpenD, PAGE } = require("./opend");
const { Notices, answerOrder } = require("./notices");
const { Server } = require("./server");
const { Updates } = require("./updates");

if (process.env.TRADER_USER_DATA) app.setPath("userData", process.env.TRADER_USER_DATA); // tests use their own folder
if (process.platform === "win32") app.setAppUserModelId("app.jdraj.trader"); // Windows shows notifications only for an app it knows from the start menu
if (process.platform === "win32") app.setToastActivatorCLSID("{7C1B7E0E-5D0B-4E43-9C35-2B8E0B6B7A41}"); // the same on every start, so buttons on older notifications still find Trader
const hidden = process.argv.includes("--hidden"); // started with Windows
const inUserData = (name) => path.join(app.getPath("userData"), name);
const dataDir = inUserData("data"), logFile = inUserData("server.log");

let win = null, tray = null, address = "", closing = false, stopped = false;
const send = (channel, value) => { if (win && !win.isDestroyed()) win.webContents.send(channel, value); };

const prefs = {
  read() { try { return JSON.parse(fs.readFileSync(inUserData("desktop.json"), "utf8")); } catch { return {}; } },
  write(change) { fs.writeFileSync(inUserData("desktop.json"), JSON.stringify({ ...prefs.read(), ...change })); },
};

const server = new Server({
  packaged: app.isPackaged, resources: process.resourcesPath, dataDir, logFile,
  onCrash: () => { if (!closing) problem("Trader stopped working", "Its background program closed unexpectedly."); },
});
const updates = new Updates({ updater: app.isPackaged ? require("electron-updater").autoUpdater : null, changed: (s) => send("update:changed", s) });
const opend = new OpenD({
  fetch: (url, options) => net.fetch(url, options), open: (file) => shell.openPath(file), changed: (job) => send("opend:changed", job),
  sevenZip: require("7zip-bin").path7za.replace(`app.asar${path.sep}`, `app.asar.unpacked${path.sep}`),
});

const show = () => { if (!win || win.isDestroyed()) return; if (win.isMinimized()) win.restore(); win.show(); win.focus(); };
const keeps = () => !!tray && prefs.read().keepRunning !== false;
/** `buttons` maps the text of a button to what it does. Only Windows and macOS show them. */
const notify = (title, body, clicked = () => {}, buttons = {}) => {
  const texts = Object.keys(buttons);
  const n = new Notification({ title, body, ...(texts.length && { actions: texts.map((text) => ({ type: "button", text })), timeoutType: "never" }) });
  n.on("click", () => { notify.used = Date.now(); show(); clicked(); notify.open.delete(n); });
  n.on("action", (e) => { notify.used = Date.now(); notify.open.delete(n); buttons[texts[e.actionIndex]]?.(); });
  n.on("close", () => notify.open.delete(n));
  notify.open.add(n); // or it is cleaned up before it can be clicked
  if (notify.open.size > 50) notify.open.delete(notify.open.values().next().value);
  n.show();
};
notify.open = new Set();
notify.used = 0;

/** Tells about an event. An order that waits for approval gets buttons for it. */
const announce = (title, text, event) => {
  const open = () => send("notice:open", event);
  const answer = (yes) => async () => {
    const next = await answerOrder(address, event.ticket_id, yes);
    send("orders:changed");
    if (next) notify(next.title, next.text, next.review ? open : () => send("notice:open", { kind: "order", symbol: event.symbol, ticket_id: null }));
  };
  notify(title, text, open, event.ticket_id ? { Approve: answer(true), Dismiss: answer(false) } : {});
};
const notices = new Notices({
  look: (after) => fetch(`${address}/api/alerts/new${after == null ? "" : `?after=${after}`}`, { signal: AbortSignal.timeout(5000) }).then((r) => r.json()),
  last: () => prefs.read().lastNotice, keep: (lastNotice) => prefs.write({ lastNotice }),
  inUse: () => !!win && !win.isDestroyed() && win.isVisible() && win.isFocused(), // the page shows them itself then
  show: announce,
});

/** The icon next to the clock, from where a closed window opens again. */
function createTray() {
  try {
    tray = new Tray(nativeImage.createFromPath(path.join(__dirname, "tray.png")));
  } catch (e) {
    return console.error(e); // then closing the window quits, as there would be no way back to it
  }
  tray.setToolTip("Trader");
  tray.on("click", show);
  tray.setContextMenu(Menu.buildFromTemplate([{ label: "Open Trader", click: show }, { label: "Stop everything", click: stopEverything }, { type: "separator" }, { label: "Quit Trader", click: async () => { if (!closing && await mayClose("Quit")) await quit(); } }]));
}

async function stopEverything() {
  if (!address) return;
  const { response } = await dialog.showMessageBox({ type: "warning", title: "Trader", message: "Stop everything with real money?", detail: "This stops every strategy on your real account, withdraws its orders waiting for your approval, and cancels buys that haven't filled yet, also those you placed in the Moomoo app. What you hold and its stop losses stay. Simulation and Paper Trading keep running.", buttons: ["Stop everything", "Cancel"], defaultId: 0, cancelId: 1 });
  if (response !== 0) return;
  const r = await fetch(`${address}/api/stop-everything`, { method: "POST" }).then((x) => (x.ok ? x.json() : null)).catch(() => null);
  send("orders:changed");
  if (!r) notify("Not everything stopped", "Trader didn't answer. Open it and try again.");
  else if (r.problems.length) notify("Check the Moomoo app", `Real-money strategies are stopped, but an order may still be open. ${r.problems[0]}`);
  else notify("Real-money trading is stopped", `${r.strategies} strategies stopped, ${r.withdrawn} orders withdrawn, ${r.cancelled} cancelled at Moomoo.`);
}

async function problem(title, text) {
  const { response } = await dialog.showMessageBox({ type: "error", title: "Trader", message: title, detail: `${text}\n\nDetails are in ${logFile}`, buttons: ["Restart Trader", "Open details", "Close"], defaultId: 0, cancelId: 2 });
  if (response === 1) await shell.openPath(logFile);
  if (response === 0) app.relaunch();
  await quit();
}

/** Asks first if closing would stop something. True means go ahead. */
async function mayClose(action) {
  const busy = await fetch(`${address}/api/busy`, { signal: AbortSignal.timeout(3000) }).then((r) => r.json()).catch(() => null);
  const lines = [];
  if (busy?.stops) lines.push(`${busy.stops === 1 ? "A stop loss isn't" : `${busy.stops} stop losses aren't`} at Moomoo yet. Trader places it after the buy fills, and only while it's open.`);
  if (busy?.automations) lines.push(busy.automations === 1 ? "A strategy is trading a simulation account. It pauses until you open Trader again."
    : `${busy.automations} strategies are trading simulation accounts. They pause until you open Trader again.`);
  if (busy?.runs) lines.push(`${busy.runs === 1 ? "A strategy is" : `${busy.runs} strategies are`} watching your Moomoo account. Until you open Trader again, no orders are written, and stop losses on a Moomoo Paper Trading account aren't watched.`);
  if (busy?.plans) lines.push(`${busy.plans === 1 ? "A step plan is" : `${busy.plans} step plans are`} watching prices. Until you open Trader again, no steps are written, and stop losses of plans on a Moomoo Paper Trading account aren't watched.`);
  if (!lines.length) return true;
  const { response } = await dialog.showMessageBox(...(win.isVisible() ? [win] : []), { type: "warning", title: "Trader", message: `${action} Trader now?`, detail: lines.join("\n\n"), buttons: [action, "Keep open"], defaultId: 1, cancelId: 1 });
  return response === 0;
}

async function quit() {
  closing = true;
  notices.stop();
  tray?.destroy();
  tray = null;
  opend.cancel();
  await server.stop();
  stopped = true;
  app.quit();
}

function createWindow() {
  win = new BrowserWindow({
    width: 1440, height: 900, minWidth: 420, minHeight: 600, show: !hidden, backgroundColor: "#050608", title: "Trader", autoHideMenuBar: true,
    webPreferences: { preload: path.join(__dirname, "preload.js"), contextIsolation: true, nodeIntegration: false, sandbox: true },
  });
  win.removeMenu();
  const outside = (url) => { if (/^https?:\/\//i.test(url)) shell.openExternal(url); };
  win.webContents.setWindowOpenHandler(({ url }) => { outside(url); return { action: "deny" }; });
  win.webContents.on("will-navigate", (e) => { if (new URL(e.url).origin !== address) { e.preventDefault(); outside(e.url); } });
  win.webContents.on("context-menu", (_e, p) => {
    if (!p.isEditable && !p.selectionText.trim()) return;
    Menu.buildFromTemplate([...(p.isEditable ? [{ role: "cut", enabled: p.editFlags.canCut }] : []), { role: "copy", enabled: p.editFlags.canCopy },
      ...(p.isEditable ? [{ role: "paste", enabled: p.editFlags.canPaste }] : []), { type: "separator" }, { role: "selectAll" }]).popup({ window: win });
  });
  let asking = false;
  win.on("close", async (e) => {
    if (stopped) return;
    e.preventDefault();
    if (asking || closing) return;
    if (keeps() && address) {
      win.hide();
      if (!prefs.read().toldHiding) { prefs.write({ toldHiding: true }); notify("Trader is still running", "Alerts, stop losses and strategies keep working. To quit, right-click Trader's icon next to the clock."); }
      return;
    }
    asking = true;
    if (await mayClose("Close")) await quit();
    asking = false;
  });
}

/** Opens OpenD with Trader when the user trades through Moomoo and hasn't switched this off. */
async function openMoomoo() {
  if (prefs.read().openOpenD === false) return;
  const m = await fetch(`${address}/api/moomoo`).then((r) => r.json()).catch(() => null);
  if (m?.on && !m.connected && (await opend.status()).installed) await opend.launch().catch((e) => console.error(e));
}

const canLogin = app.isPackaged && process.platform === "win32";
const background = () => ({ keep: prefs.read().keepRunning !== false, canLogin, login: canLogin && app.getLoginItemSettings({ args: ["--hidden"] }).openAtLogin });

const handlers = {
  "info": () => ({ version: app.getVersion(), firstRun: !prefs.read().welcomed }),
  "data:fresh": () => prefs.write({ welcomed: true }),
  /** Resolves with null when cancelled. */
  "data:bring": async () => {
    const picked = await dialog.showOpenDialog(win, { title: "Choose your old Trader folder", properties: ["openDirectory"], defaultPath: app.getPath("downloads") });
    if (picked.canceled) return null;
    const from = findData(picked.filePaths[0]);
    if (!from) return { error: "There's no Trader data in that folder. Choose the folder that has run.py in it." };
    if (await fetch("http://127.0.0.1:8787/api/accounts").then((r) => r.ok, () => false)) return { error: "The old Trader is still running. Close its window first, then try again." };
    closing = true; // so the server going away isn't reported as a crash
    let failed;
    try {
      await server.stop();
      try { bringOver(from, dataDir); prefs.write({ welcomed: true }); } catch (e) { failed = e.message; }
      address = await server.start();
    } catch (e) {
      await problem("Trader couldn't start", e.message);
      return null;
    }
    closing = false;
    if (failed) return { error: `Your data couldn't be copied: ${failed}` };
    setImmediate(() => win.loadURL(address)); // after this answer reaches the page
    return {};
  },
  /** Saves what the page shows for printing, then opens it. Resolves with null when cancelled. */
  "pdf:save": async (name) => {
    const suggested = `${String(name).replace(/[^\w .-]/g, "").slice(0, 80) || "Trader"}.pdf`;
    const picked = await dialog.showSaveDialog(win, { title: "Save as PDF", defaultPath: path.join(app.getPath("documents"), suggested), filters: [{ name: "PDF", extensions: ["pdf"] }] });
    if (picked.canceled || !picked.filePath) return null;
    try {
      fs.writeFileSync(picked.filePath, await win.webContents.printToPDF({ preferCSSPageSize: true, printBackground: true }));
    } catch (e) {
      if (["EBUSY", "EPERM", "EACCES"].includes(e.code)) return { error: "Windows didn't let Trader write that file. If it's open in another program, close it there, or choose another name or folder." };
      return { error: `The PDF couldn't be saved: ${e.message}` };
    }
    shell.openPath(picked.filePath).then((problem) => { if (problem) console.error(problem); });
    return { file: path.basename(picked.filePath) };
  },
  "update:status": () => updates.status,
  "update:check": () => updates.check(),
  "update:download": () => updates.download(),
  "update:install": async () => {
    if (updates.status.state !== "ready" || !(await mayClose("Restart"))) return;
    closing = true;
    opend.cancel();
    await server.stop(); // Windows can't replace files that are in use
    stopped = true;
    updates.updater.quitAndInstall(true, true);
  },
  "background:status": () => background(),
  "background:set": (change) => {
    if (typeof change?.keep === "boolean") prefs.write({ keepRunning: change.keep });
    if (typeof change?.login === "boolean" && canLogin) app.setLoginItemSettings({ openAtLogin: change.login, args: ["--hidden"] });
    return background();
  },
  "opend:status": async () => ({ ...(await opend.status()), autoStart: prefs.read().openOpenD !== false }),
  "opend:download": () => { opend.setUp(null); },
  "opend:choose": async () => {
    const picked = await dialog.showOpenDialog(win, { title: "Choose the OpenD file from Moomoo", properties: ["openFile"], defaultPath: app.getPath("downloads"), filters: [{ name: "OpenD for Windows", extensions: ["7z", "exe"] }] });
    if (!picked.canceled) opend.setUp(picked.filePaths[0]);
  },
  "opend:cancel": () => opend.cancel(),
  "opend:launch": () => opend.launch(),
  "opend:page": () => shell.openExternal(PAGE),
  "opend:auto": (on) => prefs.write({ openOpenD: !!on }),
};

async function main() {
  app.on("second-instance", show);
  app.on("window-all-closed", () => {}); // `quit` decides
  app.on("before-quit", (e) => { if (!stopped) { e.preventDefault(); quit(); } });
  session.defaultSession.setPermissionRequestHandler((_wc, permission, allow) => allow(permission === "clipboard-sanitized-write"));
  for (const [name, handle] of Object.entries(handlers)) {
    ipcMain.handle(name, (event, value) => {
      if (new URL(event.senderFrame.url).origin !== address) throw new Error("Not allowed");
      return handle(value);
    });
  }
  if (process.platform === "win32") Notification.handleActivation(() => setTimeout(() => { if (Date.now() - notify.used > 2000) show(); }, 500)); // one from before a restart, whose buttons no longer do anything
  createWindow();
  createTray();
  await win.loadFile(path.join(__dirname, "starting.html"));
  try {
    address = await server.start();
  } catch (e) {
    if (!closing) await problem("Trader couldn't start", e.message);
    return;
  }
  if (closing) return;
  await win.loadURL(address);
  updates.watch();
  notices.start();
  openMoomoo();
}

if (app.requestSingleInstanceLock()) app.whenReady().then(main);
else app.exit();
