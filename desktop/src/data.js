// Brings over accounts, chats and settings from a copy of Trader that was run with `python run.py`.
const fs = require("node:fs");
const path = require("node:path");

const FILES = ["trader.db", "trader.db-wal", "keys.json"];

/** Accepts the data folder itself or the Trader folder around it. */
function findData(folder) {
  for (const place of [folder, path.join(folder, "data")]) {
    const file = path.join(place, "trader.db");
    if (!fs.existsSync(file)) continue;
    const head = Buffer.alloc(15), fd = fs.openSync(file, "r");
    try { fs.readSync(fd, head, 0, 15, 0); } finally { fs.closeSync(fd); }
    if (head.toString("latin1") === "SQLite format 3") return place;
  }
  return null;
}

/** Copies the old data in. What was there before is kept in a folder beside it, whose path is returned. */
function bringOver(from, dataDir) {
  if (path.resolve(from) === path.resolve(dataDir)) throw new Error("That is the folder Trader already uses.");
  const fresh = `${dataDir}-new`;
  fs.rmSync(fresh, { recursive: true, force: true });
  fs.mkdirSync(fresh, { recursive: true });
  for (const name of FILES) if (fs.existsSync(path.join(from, name))) fs.copyFileSync(path.join(from, name), path.join(fresh, name));
  let kept = null;
  if (fs.existsSync(dataDir)) {
    kept = `${dataDir}-before-${new Date().toISOString().replace(/[:.]/g, "-")}`;
    fs.renameSync(dataDir, kept);
  }
  fs.renameSync(fresh, dataDir);
  return kept;
}

module.exports = { findData, bringOver };
