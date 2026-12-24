// Looks for a newer release on GitHub. Nothing is downloaded or installed until the user asks.
const EVERY = 3 * 60 * 60 * 1000;

class Updates {
  /** @param {{updater: import("electron-updater").AppUpdater | null, changed: (s: object) => void}} options no updater when run from source */
  constructor({ updater, changed }) {
    this.updater = updater;
    this.changed = changed;
    this.status = { state: updater ? "idle" : "unsupported" };
    if (!updater) return;
    updater.autoDownload = false;
    updater.autoInstallOnAppQuit = true;
    updater.on("checking-for-update", () => this.set({ state: "checking" }));
    updater.on("update-available", (i) => this.set({ state: "available", version: i.version }));
    updater.on("update-not-available", () => this.set({ state: "none" }));
    updater.on("download-progress", (p) => this.set({ state: "downloading", percent: Math.round(p.percent) }));
    updater.on("update-downloaded", (i) => this.set({ state: "ready", version: i.version }));
    updater.on("error", (e) => {
      console.error(e);
      this.set({ state: "error", message: this.status.state === "downloading" ? "The update couldn't be downloaded. Check your internet connection, then try again."
        : "Trader couldn't check for updates. Check your internet connection, then try again." });
    });
  }

  set(s) { this.status = s; this.changed(s); }

  async check() {
    if (this.updater && ["idle", "none", "error"].includes(this.status.state)) await this.updater.checkForUpdates().catch(() => {}); // the error event reports it
    return this.status;
  }

  async download() {
    if (this.status.state === "available") {
      this.set({ state: "downloading", percent: 0 });
      await this.updater.downloadUpdate().catch(() => {});
    }
    return this.status;
  }

  watch() {
    if (!this.updater) return;
    setTimeout(() => this.check(), 8000);
    setInterval(() => this.check(), EVERY);
  }
}

module.exports = { Updates };
