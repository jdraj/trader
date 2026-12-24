// Starts and stops the Python server that does the app's work.
const { spawn, execFile } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const readline = require("node:readline");

const REPO = path.join(__dirname, "..", "..");
const START_LIMIT = 90_000; // the first start on a slow disk, with a virus scanner reading every file

function command(packaged, resources) {
  if (packaged) return { python: path.join(resources, "server", "python.exe"), cwd: path.join(resources, "server", "app") };
  return { python: path.join(REPO, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python"), cwd: REPO };
}

class Server {
  /** @param {{packaged: boolean, resources: string, dataDir: string, logFile: string, onCrash: () => void}} options */
  constructor(options) {
    this.options = options;
    this.child = null;
  }

  /** Resolves with the address once the server answers. */
  start() {
    const { packaged, resources, dataDir, logFile, onCrash } = this.options;
    const { python, cwd } = command(packaged, resources);
    fs.mkdirSync(dataDir, { recursive: true });
    const log = fs.openSync(logFile, "w");
    const child = spawn(python, ["-m", "trader.desktop"], {
      cwd, windowsHide: true, stdio: ["pipe", "pipe", log], env: { ...process.env, TRADER_DATA_DIR: dataDir, PYTHONUNBUFFERED: "1" },
    });
    fs.closeSync(log);
    child.stdin.on("error", () => {}); // it may already have gone when we close it
    this.child = child;
    return new Promise((resolve, reject) => {
      let started = false;
      const fail = (why) => { clearTimeout(timer); reject(new Error(why)); };
      const timer = setTimeout(() => { fail("It took too long to start."); this.stop(); }, START_LIMIT);
      child.once("error", (e) => { if (this.child === child) this.child = null; fail(e.message); });
      child.once("exit", (code) => {
        const expected = this.child !== child;
        if (!expected) this.child = null;
        if (!started) fail(`It stopped while starting (code ${code}).`);
        else if (!expected) onCrash();
      });
      readline.createInterface({ input: child.stdout }).on("line", (line) => {
        if (started || !line.startsWith('{"port"')) return;
        started = true;
        clearTimeout(timer);
        resolve(`http://127.0.0.1:${JSON.parse(line).port}`);
      });
    });
  }

  /** Lets it finish cleanly, and ends it if it doesn't. */
  async stop() {
    const child = this.child;
    this.child = null;
    if (!child || child.exitCode !== null || child.signalCode !== null) return;
    const gone = new Promise((resolve) => child.once("exit", resolve));
    child.stdin.end();
    const timer = setTimeout(() => {
      if (process.platform === "win32") execFile("taskkill", ["/pid", String(child.pid), "/T", "/F"], { windowsHide: true }, () => {});
      else child.kill("SIGKILL");
    }, 12_000);
    await gone;
    clearTimeout(timer);
  }
}

module.exports = { Server };
