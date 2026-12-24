// Updates the installed copy named in TRADER_EXE to the version in the folder given, through the buttons a user clicks.
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");
const { _electron } = require("playwright");

const exe = process.env.TRADER_EXE, folder = process.argv[2];
const version = () => execFileSync("powershell", ["-NoProfile", "-Command", "(Get-Item -LiteralPath $env:TRADER_EXE).VersionInfo.ProductVersion"], { encoding: "utf8" }).trim();
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

async function main() {
  const feed = http.createServer((req, res) => {
    const file = path.join(folder, path.basename(decodeURIComponent(new URL(req.url, "http://x").pathname)));
    if (!fs.existsSync(file)) return res.writeHead(404).end();
    res.writeHead(200, { "content-length": fs.statSync(file).size });
    fs.createReadStream(file).pipe(res);
  });
  await new Promise((r) => feed.listen(0, "127.0.0.1", r));
  // The installed copy looks at GitHub. Only that address is changed for the test.
  const config = path.join(path.dirname(exe), "resources", "app-update.yml");
  assert.match(fs.readFileSync(config, "utf8"), /provider: github/);
  fs.writeFileSync(config, `provider: generic\nurl: http://127.0.0.1:${feed.address().port}\nupdaterCacheDirName: trader-test-updater\n`);

  const before = version();
  const app = await _electron.launch({ executablePath: exe, args: [], timeout: 120000, env: { ...process.env, TRADER_USER_DATA: fs.mkdtempSync(path.join(os.tmpdir(), "trader-update-")) } });
  app.process().stdout.on("data", (d) => process.stdout.write(`app: ${d}`));
  app.process().stderr.on("data", (d) => process.stdout.write(`app: ${d}`));
  const page = await app.firstWindow();
  page.setDefaultTimeout(120000);
  await page.waitForURL(/127\.0\.0\.1/);
  await page.getByRole("button", { name: "Start fresh" }).click();
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  await page.getByText("Version 1.1.0 is available.").waitFor();
  await page.screenshot({ path: path.join(__dirname, "..", "release", "screenshots", "update.png") });
  await page.getByRole("button", { name: "Download", exact: true }).click();
  const restart = page.getByRole("main").getByRole("button", { name: "Restart to update" });
  await restart.waitFor().catch(async (e) => { console.log("shown instead:", await page.locator("[role=status]").allInnerTexts()); throw e; });
  console.log("ok  downloaded");
  const closed = app.waitForEvent("close", { timeout: 90000 });
  await restart.click();
  await closed.catch(async (e) => { console.log(version(), execFileSync("tasklist", { encoding: "utf8" }).split("\n").filter((l) => /trader|python/i.test(l)).join("\n")); throw e; });
  console.log("ok  closed to install");
  for (let i = 0; i < 90 && !version().startsWith("1.1.0"); i++) await wait(2000);
  assert.ok(version().startsWith("1.1.0"), `still ${version()}`);
  let running = "";
  for (let i = 0; i < 30 && !running.includes("Trader.exe"); i++) { await wait(2000); running = execFileSync("tasklist", { encoding: "utf8" }); }
  assert.match(running, /Trader\.exe/, "Trader opens again by itself");
  console.log(`ok  updated from ${before} to ${version()} and reopened`);
  execFileSync("taskkill", ["/IM", "Trader.exe", "/T", "/F"]);
  feed.close();
}

main().then(() => process.exit(0), (e) => { console.error(e); process.exit(1); });
