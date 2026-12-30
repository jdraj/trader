const { contextBridge, ipcRenderer } = require("electron");

const listen = (channel) => (fn) => {
  const handler = (_event, value) => fn(value);
  ipcRenderer.on(channel, handler);
  return () => ipcRenderer.removeListener(channel, handler);
};

/** The only doorway from the page to the computer. */
contextBridge.exposeInMainWorld("desktop", {
  info: () => ipcRenderer.invoke("info"),
  startFresh: () => ipcRenderer.invoke("data:fresh"),
  bringOver: () => ipcRenderer.invoke("data:bring"),
  savePdf: (name) => ipcRenderer.invoke("pdf:save", name),
  updates: {
    status: () => ipcRenderer.invoke("update:status"),
    check: () => ipcRenderer.invoke("update:check"),
    download: () => ipcRenderer.invoke("update:download"),
    install: () => ipcRenderer.invoke("update:install"),
    onChange: listen("update:changed"),
  },
  background: { status: () => ipcRenderer.invoke("background:status"), set: (change) => ipcRenderer.invoke("background:set", change) },
  onNotice: listen("notice:open"),
  onOrders: listen("orders:changed"),
  opend: {
    status: () => ipcRenderer.invoke("opend:status"),
    download: () => ipcRenderer.invoke("opend:download"),
    choose: () => ipcRenderer.invoke("opend:choose"),
    cancel: () => ipcRenderer.invoke("opend:cancel"),
    launch: () => ipcRenderer.invoke("opend:launch"),
    page: () => ipcRenderer.invoke("opend:page"),
    autoStart: (on) => ipcRenderer.invoke("opend:auto", on),
    onChange: listen("opend:changed"),
  },
});
