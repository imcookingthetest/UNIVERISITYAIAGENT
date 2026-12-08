"use strict";
// University Agent - Electron main process. Starts and supervises the local Python backend.
const { app, BrowserWindow, ipcMain, dialog, clipboard, shell, session } = require("electron");
const { spawn, execFile } = require("node:child_process");
const crypto = require("node:crypto");
const path = require("node:path");
const fs = require("node:fs");

const REPO = path.resolve(__dirname, "..", "..", "..");
const BACKEND_DIR = path.join(REPO, "app", "backend");
const PYTHON = [path.join(REPO, ".venv", "Scripts", "python.exe"), "python"].find((p) => p === "python" || fs.existsSync(p));
const DEV_URL = process.env.ELECTRON_DEV_URL || null;

let win = null;
let backend = null;
const state = { port: null, token: crypto.randomBytes(24).toString("hex"), status: "starting", error: null, log: [] };

function pushLog(line) {
  state.log.push(line);
  if (state.log.length > 200) state.log.shift();
}

function emitStatus() {
  if (win && !win.isDestroyed()) win.webContents.send("backend:status", publicState());
}

function publicState() {
  return { port: state.port, token: state.token, status: state.status, error: state.error };
}

function killBackend() {
  return new Promise((resolve) => {
    if (!backend || backend.exitCode !== null) return resolve();
    const pid = backend.pid;
    // /T kills the whole process tree (uvicorn workers, audio threads).
    execFile("taskkill", ["/PID", String(pid), "/T", "/F"], () => resolve());
  });
}

function startBackend() {
  state.status = "starting";
  state.error = null;
  state.port = null;
  emitStatus();
  const env = { ...process.env, UA_API_TOKEN: state.token, PYTHONUNBUFFERED: "1", PYTHONPATH: BACKEND_DIR };
  backend = spawn(PYTHON, ["-m", "universityagent"], { cwd: BACKEND_DIR, env, windowsHide: true });
  const timer = setTimeout(() => {
    if (state.status === "starting") {
      state.status = "error";
      state.error = "The local backend did not start within 40 seconds.";
      emitStatus();
    }
  }, 40000);
  let buf = "";
  backend.stdout.on("data", (d) => {
    buf += d.toString();
    let i;
    while ((i = buf.indexOf("\n")) >= 0) {
      const line = buf.slice(0, i).trim();
      buf = buf.slice(i + 1);
      pushLog(line);
      const m = /^UA_READY (\d+)$/.exec(line);
      if (m) {
        clearTimeout(timer);
        state.port = Number(m[1]);
        state.status = "ready";
        emitStatus();
      }
    }
  });
  backend.stderr.on("data", (d) => pushLog(d.toString().trim().slice(0, 500)));
  backend.on("exit", (code) => {
    clearTimeout(timer);
    if (state.status !== "stopping") {
      state.status = "error";
      state.error = `The local backend stopped unexpectedly (exit code ${code}). ${state.log.slice(-3).join(" ")}`;
      emitStatus();
    }
  });
  backend.on("error", (e) => {
    clearTimeout(timer);
    state.status = "error";
    state.error = `Could not launch Python: ${e.message}`;
    emitStatus();
  });
}

function createWindow() {
  win = new BrowserWindow({
    width: 1360,
    height: 880,
    minWidth: 900,
    minHeight: 600,
    backgroundColor: "#08090b",
    title: "University Agent",
    titleBarStyle: "hidden",
    titleBarOverlay: { color: "#08090b", symbolColor: "#a4a9b2", height: 48 },
    show: false,
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      spellcheck: false,
    },
  });
  win.once("ready-to-show", () => win.show());
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https:\/\//.test(url)) shell.openExternal(url);
    return { action: "deny" };
  });
  win.webContents.on("will-navigate", (e, url) => {
    if (!url.startsWith("file://") && !(DEV_URL && url.startsWith(DEV_URL))) e.preventDefault();
  });
  if (DEV_URL) win.loadURL(DEV_URL);
  else win.loadFile(path.join(__dirname, "..", "dist", "index.html"));
}

// Microphone permission is requested only for our own window.
function setupPermissions() {
  session.defaultSession.setPermissionRequestHandler((_wc, permission, cb) => cb(permission === "media"));
}

ipcMain.handle("backend:get", () => publicState());
ipcMain.handle("backend:restart", async () => {
  state.status = "stopping";
  await killBackend();
  startBackend();
  return publicState();
});
ipcMain.handle("backend:log", () => state.log.slice(-40));

ipcMain.handle("dialog:open", async (_e, kind) => {
  const filters = {
    materials: [{ name: "Course materials", extensions: ["pdf", "pptx", "png", "jpg", "jpeg", "webp"] }],
    images: [{ name: "Images", extensions: ["png", "jpg", "jpeg", "webp", "bmp", "gif"] }],
  }[kind];
  const r = await dialog.showOpenDialog(win, { properties: ["openFile", "multiSelections"], filters });
  return r.canceled ? [] : r.filePaths;
});

// `assets`: { "notes_assets/<file>.svg": "<svg…>" } produced by the backend (graphs and diagrams as static images). They are
// written next to the chosen .md in a folder named after it, and the links in the Markdown are rewritten to that folder.
// `assets`: SVG text by relative path; `binary`: base64 (PNG fallbacks and original photographs). Only plain file names are written,
// into a "<name>_assets" folder next to the .md, and the links in the .md are rewritten to that folder (relative paths only).
ipcMain.handle("dialog:save", async (_e, defaultName, content, assets, binary) => {
  const r = await dialog.showSaveDialog(win, { defaultPath: defaultName, filters: [{ name: "Markdown", extensions: ["md"] }] });
  if (r.canceled || !r.filePath) return null;
  let text = String(content);
  const text_entries = assets && typeof assets === "object" ? Object.entries(assets) : [];
  const bin_entries = binary && typeof binary === "object" ? Object.entries(binary) : [];
  if (text_entries.length || bin_entries.length) {
    const folder = path.basename(r.filePath, path.extname(r.filePath)).replace(/[^\w\-]+/g, "_") + "_assets";
    const dir = path.join(path.dirname(r.filePath), folder);
    fs.mkdirSync(dir, { recursive: true });
    for (const [rel, svg] of text_entries) {
      const file = path.basename(String(rel));                         // only the file name: never a path chosen by the caller
      if (!/^[\w\-]+\.svg$/.test(file)) continue;
      fs.writeFileSync(path.join(dir, file), String(svg), "utf8");
    }
    for (const [rel, b64] of bin_entries) {
      const file = path.basename(String(rel));
      if (!/^[\w\-]+\.(png|jpe?g|webp|gif|bmp)$/i.test(file)) continue;
      fs.writeFileSync(path.join(dir, file), Buffer.from(String(b64), "base64"));
    }
    text = text.split("notes_assets/").join(folder + "/");
  }
  fs.writeFileSync(r.filePath, text, "utf8");
  return r.filePath;
});

ipcMain.handle("clipboard:image", () => {
  const img = clipboard.readImage();
  return img.isEmpty() ? null : img.toPNG().toString("base64");
});
ipcMain.handle("clipboard:text", (_e, text) => clipboard.writeText(String(text)));
ipcMain.handle("shell:reveal", (_e, p) => shell.showItemInFolder(String(p)));

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (win) {
      if (win.isMinimized()) win.restore();
      win.focus();
    }
  });
  app.whenReady().then(() => {
    setupPermissions();
    startBackend();
    createWindow();
  });
  app.on("window-all-closed", () => app.quit());
  let quitting = false;
  app.on("before-quit", async (e) => {
    if (quitting) return;
    quitting = true;
    e.preventDefault();
    state.status = "stopping";
    await killBackend();
    app.exit(0);
  });
}
