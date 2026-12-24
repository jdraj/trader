// Trader's desktop window. It starts the Python server, shows its page, and handles updates and Moomoo's OpenD.
const { app, BrowserWindow, dialog, ipcMain, Menu, net, session, shell } = require("electron");
const fs = require("node:fs");
const path = require("node:path");
const { bringOver, findData } = require("./data");
const { OpenD, PAGE } = require("./opend");
const { Server } = require("./server");
const { Updates } = require("./updates");

if (process.env.TRADER_USER_DATA) app.setPath("userData", process.env.TRADER_USER_DATA); // tests use their own folder
const inUserData = (name) => path.join(app.getPath("userData"), name);
const dataDir = inUserData("data"), logFile = inUserData("server.log");

let win = null, address = "", closing = false, stopped = false;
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
  if (!lines.length) return true;
  const { response } = await dialog.showMessageBox(win, { type: "warning", title: "Trader", message: `${action} Trader now?`, detail: lines.join("\n\n"), buttons: [action, "Keep open"], defaultId: 1, cancelId: 1 });
  return response === 0;
}

async function quit() {
  closing = true;
  opend.cancel();
  await server.stop();
  stopped = true;
  app.quit();
}

function createWindow() {
  win = new BrowserWindow({
    width: 1440, height: 900, minWidth: 420, minHeight: 600, backgroundColor: "#050608", title: "Trader", autoHideMenuBar: true,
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
  app.on("second-instance", () => { if (win) { if (win.isMinimized()) win.restore(); win.focus(); } });
  app.on("window-all-closed", () => {}); // `quit` decides
  app.on("before-quit", (e) => { if (!stopped) { e.preventDefault(); quit(); } });
  session.defaultSession.setPermissionRequestHandler((_wc, permission, allow) => allow(permission === "clipboard-sanitized-write"));
  for (const [name, handle] of Object.entries(handlers)) {
    ipcMain.handle(name, (event, value) => {
      if (new URL(event.senderFrame.url).origin !== address) throw new Error("Not allowed");
      return handle(value);
    });
  }
  createWindow();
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
  openMoomoo();
}

if (app.requestSingleInstanceLock()) app.whenReady().then(main);
else app.exit();
