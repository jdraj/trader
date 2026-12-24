// Gets Moomoo's OpenD onto the computer and opens it. Trader doesn't include OpenD: it downloads it from Moomoo, or uses
// a file the user downloaded, and runs it only when Windows confirms that Moomoo signed it.
const { execFile } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { Readable, Transform } = require("node:stream");
const { pipeline } = require("node:stream/promises");

const LATEST = "https://www.moomoo.com/download/fetch-lasted-link?name=opend-windows"; // Moomoo's own spelling
const PAGE = "https://www.moomoo.com/download/OpenAPI";
const SIGNER = "Moomoo Technologies Inc.";
const PROGRAM = "moomoo_OpenD.exe";

function run(file, args, options = {}) {
  return new Promise((resolve, reject) => execFile(file, args, { windowsHide: true, maxBuffer: 1e7, ...options },
    (error, stdout) => (error ? reject(error) : resolve(stdout.trim()))));
}

/** Values go in through the environment, so no file name can be read as a command. */
function powershell(script, env = {}) {
  const exe = path.join(process.env.SystemRoot || "C:\\Windows", "System32", "WindowsPowerShell", "v1.0", "powershell.exe");
  const clean = { ...process.env, ...env };
  for (const k of Object.keys(clean)) if (k.toLowerCase() === "psmodulepath") delete clean[k]; // a newer PowerShell's modules break this one
  return run(exe, ["-NoProfile", "-NonInteractive", "-Command", `$ErrorActionPreference='Stop'; ${script}`], { env: clean });
}

async function checkSigner(file) {
  const answer = await powershell("$s=Get-AuthenticodeSignature -LiteralPath $env:TRADER_FILE; if ($s.SignerCertificate) { \"$($s.Status)|$($s.SignerCertificate.GetNameInfo('SimpleName',$false))\" }", { TRADER_FILE: file });
  if (answer !== `Valid|${SIGNER}`) throw new Error("Windows couldn't confirm that this file comes from Moomoo, so Trader didn't open it.");
}

/** Where Moomoo's installer put OpenD, or null. */
async function find() {
  if (process.platform !== "win32") return null;
  const usual = path.join(process.env.APPDATA || "", "moomoo_OpenD", PROGRAM);
  if (fs.existsSync(usual)) return usual;
  const places = await powershell("$k='HKCU:','HKLM:' | % { \"$_\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*\"; \"$_\\Software\\WOW6432Node\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*\" }; "
    + "Get-ItemProperty $k -ErrorAction SilentlyContinue | ? { $_.DisplayName -like '*moomoo*OpenD*' } | % { $_.InstallLocation; $_.UninstallString }").catch(() => "");
  for (const line of places.split(/\r?\n/).map((l) => l.trim().replace(/^"|"$/g, "")).filter(Boolean)) {
    const file = path.join(line.toLowerCase().endsWith(".exe") ? path.dirname(line) : line, PROGRAM);
    if (fs.existsSync(file)) return file;
  }
  return null;
}

const isRunning = async () => (await run("tasklist", ["/FI", `IMAGENAME eq ${PROGRAM}`, "/NH", "/FO", "CSV"]).catch(() => "")).includes(PROGRAM);

async function download(fetch, to, progress, signal) {
  const res = await fetch(LATEST, { signal });
  const total = Number(res.headers.get("content-length")) || 0;
  if (!res.ok || !res.body || (res.headers.get("content-type") || "").includes("text/html")) {
    await res.body?.cancel();
    throw new Error("Moomoo's website didn't give Trader the file. Download OpenD in your browser instead, then choose the file here.");
  }
  let done = 0, shown = -1;
  const count = new Transform({ transform(chunk, _enc, next) {
    done += chunk.length;
    const percent = total ? Math.floor((100 * done) / total) : 0;
    if (percent !== shown) progress((shown = percent));
    next(null, chunk);
  } });
  await pipeline(Readable.fromWeb(res.body), count, fs.createWriteStream(to), { signal });
  if (total && done !== total) throw new Error("The download was cut off. Try again.");
}

/** Takes the installer with a window out of Moomoo's archive. `e` ignores folder names, so nothing lands elsewhere. */
async function unpack(sevenZip, archive, folder) {
  await run(sevenZip, ["e", "-y", "-r", `-o${folder}`, archive, "*OpenD-GUI*.exe"]).catch(() => {
    throw new Error("That file couldn't be opened. Choose the OpenD file for Windows that you downloaded from Moomoo.");
  });
  const name = fs.readdirSync(folder).find((n) => /OpenD-GUI.*\.exe$/i.test(n));
  if (!name) throw new Error("There's no OpenD installer in that file. Choose the Windows version from Moomoo's website.");
  return path.join(folder, name);
}

/** Runs Moomoo's installer and waits for it, but not for OpenD itself, which it may open at the end. */
async function install(file) {
  await powershell("$p=Start-Process -FilePath $env:TRADER_FILE -PassThru; $p.WaitForExit()", { TRADER_FILE: file }).catch(() => {
    throw new Error("Moomoo's installer didn't start. If Windows asked for permission, choose Yes, then try again.");
  });
}

/** One setup at a time, with its progress sent to the page. */
class OpenD {
  constructor({ fetch, sevenZip, open, changed }) {
    Object.assign(this, { fetch, sevenZip, open, changed, job: { state: "idle" }, stopper: null });
  }

  set(job) { this.job = job; this.changed(job); }

  async status() {
    return { supported: process.platform === "win32", installed: !!(await find()), job: this.job };
  }

  /** @param {string|null} file one the user chose, or null to download it */
  async setUp(file) {
    if (this.stopper) return;
    const stopper = this.stopper = new AbortController();
    let folder;
    try {
      folder = await fs.promises.mkdtemp(path.join(os.tmpdir(), "trader-opend-"));
      if (!file) {
        this.set({ state: "downloading", percent: 0 });
        file = path.join(folder, "OpenD.7z");
        await download(this.fetch, file, (percent) => this.set({ state: "downloading", percent }), stopper.signal);
      }
      this.set({ state: "unpacking" });
      const installer = file.toLowerCase().endsWith(".exe") ? file : await unpack(this.sevenZip, file, folder);
      await checkSigner(installer);
      stopper.signal.throwIfAborted();
      this.set({ state: "installing" });
      await install(installer);
      if (!(await find())) throw new Error("OpenD isn't installed yet. Try again, and finish the steps in Moomoo's installer window.");
      await this.launch();
      this.set({ state: "done" });
    } catch (e) {
      this.set(stopper.signal.aborted ? { state: "idle" } : { state: "error", message: e.message });
    } finally {
      this.stopper = null;
      if (folder) fs.promises.rm(folder, { recursive: true, force: true, maxRetries: 5, retryDelay: 1000 }).catch(() => {});
    }
  }

  cancel() { this.stopper?.abort(); }

  async launch() {
    const file = await find();
    if (!file) throw new Error("OpenD isn't installed.");
    if (await isRunning()) return;
    const problem = await this.open(file);
    if (problem) throw new Error(problem);
  }
}

module.exports = { OpenD, PAGE, LATEST, find, isRunning, checkSigner, download, unpack };
