"use strict";
const { contextBridge, ipcRenderer, webUtils } = require("electron");

contextBridge.exposeInMainWorld("ua", {
  getBackend: () => ipcRenderer.invoke("backend:get"),
  restartBackend: () => ipcRenderer.invoke("backend:restart"),
  backendLog: () => ipcRenderer.invoke("backend:log"),
  onBackendStatus: (cb) => {
    const handler = (_e, s) => cb(s);
    ipcRenderer.on("backend:status", handler);
    return () => ipcRenderer.removeListener("backend:status", handler);
  },
  pickFiles: (kind) => ipcRenderer.invoke("dialog:open", kind),
  saveMarkdown: (name, content, assets, binary) => ipcRenderer.invoke("dialog:save", name, content, assets, binary),
  clipboardImage: () => ipcRenderer.invoke("clipboard:image"),
  copyText: (t) => ipcRenderer.invoke("clipboard:text", t),
  reveal: (p) => ipcRenderer.invoke("shell:reveal", p),
  pathForFile: (file) => webUtils.getPathForFile(file),
});
