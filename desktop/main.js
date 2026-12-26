// Banco as an application: starts the server if needed and shows it in its own window.
const { app, BrowserWindow, Menu, dialog, ipcMain, screen, session, shell } = require("electron");
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

const settings = JSON.parse(fs.readFileSync(process.env.BANCO_LAUNCH || path.join(__dirname, "launch.json"), "utf8"));
const origin = `http://localhost:${settings.env.BANCO_PORT || 8765}`;
const placeFile = path.join(app.getPath("userData"), "window.json");
let window = null;
let checked = Date.now();

const ours = (url) => { try { return new URL(url).origin === origin; } catch { return false; } };
const outside = (url) => { if (/^https?:/.test(url)) void shell.openExternal(url); };

function banco(command) {
  return new Promise((resolve) => {
    const child = spawn(settings.launcher, [command], { env: { ...process.env, ...settings.env }, stdio: ["ignore", "pipe", "pipe"] });
    let output = "";
    const keep = (data) => { output = (output + data).slice(-3000); };
    child.stdout.on("data", keep);
    child.stderr.on("data", keep);
    child.on("error", (error) => resolve({ ok: false, output: error.message }));
    child.on("exit", (code) => resolve({ ok: code === 0, output }));
  });
}

async function load() {
  const started = await banco("serve");
  if (!window) return;
  if (started.ok) { await window.loadURL(`${origin}/`).catch(() => {}); return; }
  const { response } = await dialog.showMessageBox(window, {
    type: "error", message: "Banco non parte", detail: started.output.trim() || "Il server non risponde.", buttons: ["Riprova", "Chiudi"], cancelId: 1,
  });
  if (response === 0) await load(); else app.quit();
}

function savedPlace() {
  try {
    const place = JSON.parse(fs.readFileSync(placeFile, "utf8"));
    // The screen it was on may be gone.
    const visible = screen.getAllDisplays().some(({ workArea: a }) => place.x < a.x + a.width - 80 && place.x + place.width > a.x + 80 && place.y >= a.y - 10 && place.y < a.y + a.height - 80);
    return visible ? place : { width: 1440, height: 920 };
  } catch { return { width: 1440, height: 920 }; }
}

function open() {
  if (window) { if (window.isMinimized()) window.restore(); window.show(); window.focus(); return; }
  const place = savedPlace();
  window = new BrowserWindow({
    ...place, minWidth: 480, minHeight: 400, title: "Banco", backgroundColor: "#26282d",
    webPreferences: { preload: path.join(__dirname, "preload.js"), contextIsolation: true, sandbox: true, nodeIntegration: false, spellcheck: false },
  });
  if (place.maximized) window.maximize();
  const { webContents } = window;
  webContents.setWindowOpenHandler(({ url }) => { outside(url); return { action: "deny" }; });
  webContents.on("will-navigate", (event, url) => { if (!ours(url)) { event.preventDefault(); outside(url); } });
  webContents.on("did-fail-load", (event, code, text, url, main) => { if (main && code !== -3) void load(); });
  webContents.on("will-prevent-unload", (event) => {
    const choice = dialog.showMessageBoxSync(window, { type: "warning", message: "Un file si sta ancora salvando", buttons: ["Aspetta", "Chiudi lo stesso"], defaultId: 0, cancelId: 0 });
    if (choice === 1) event.preventDefault();
  });
  // If the server was stopped meanwhile, coming back is enough to have it again.
  window.on("focus", () => { if (Date.now() - checked > 5000) { checked = Date.now(); void banco("serve"); } });
  window.on("close", () => {
    try { fs.writeFileSync(placeFile, JSON.stringify({ ...window.getNormalBounds(), maximized: window.isMaximized() })); } catch { /* only the position is lost */ }
  });
  window.on("closed", () => { window = null; });
  void load();
}

function menu() {
  const mac = process.platform === "darwin";
  const stop = { label: "Esci e ferma gli agenti", click: async () => { await banco("stop"); app.quit(); } };
  const edit = [["undo", "Annulla"], ["redo", "Ripeti"], null, ["cut", "Taglia"], ["copy", "Copia"], ["paste", "Incolla"], ["selectAll", "Seleziona tutto"]];
  // Cmd+W, Cmd+R and the like belong to the editor, so no item here takes them.
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    { label: "Banco", submenu: [
      ...(mac ? [{ role: "about", label: "Informazioni su Banco" }, { type: "separator" }, { role: "hide", label: "Nascondi Banco" }, { role: "hideOthers", label: "Nascondi altre" }, { type: "separator" }] : []),
      stop, { role: "quit", label: "Esci (gli agenti continuano)" }] },
    { label: "Modifica", submenu: edit.map((item) => item ? { role: item[0], label: item[1] } : { type: "separator" }) },
    { label: "Vista", submenu: [
      { label: "Ricarica", click: () => window?.webContents.reload() }, { type: "separator" },
      { role: "resetZoom", label: "Dimensioni reali" }, { role: "zoomIn", label: "Ingrandisci" }, { role: "zoomOut", label: "Riduci" }, { type: "separator" },
      { role: "togglefullscreen", label: "Schermo intero" }, { label: "Strumenti di sviluppo", click: () => window?.webContents.toggleDevTools() }] },
    { label: "Finestra", submenu: [{ role: "minimize", label: "Contrai" }, ...(mac ? [{ role: "zoom", label: "Ridimensiona" }, { role: "front", label: "Porta tutto in primo piano" }] : [])] },
  ]));
}

ipcMain.handle("pick-folder", async (event) => {
  if (!window || !ours(event.senderFrame?.url ?? "")) return "";
  const picked = await dialog.showOpenDialog(window, { title: "Scegli il repository", buttonLabel: "Apri", properties: ["openDirectory", "createDirectory"] });
  return picked.canceled ? "" : picked.filePaths[0];
});

if (!app.requestSingleInstanceLock()) app.quit();
else {
  app.on("second-instance", open);
  app.on("activate", open);
  app.on("window-all-closed", () => { if (process.platform !== "darwin") app.quit(); });
  void app.whenReady().then(() => {
    const allowed = new Set(["notifications", "clipboard-sanitized-write", "clipboard-read"]);
    session.defaultSession.setPermissionRequestHandler((contents, permission, answer) => answer(allowed.has(permission) && ours(contents.getURL())));
    session.defaultSession.setPermissionCheckHandler((contents, permission, from) => allowed.has(permission) && ours(from));
    // Keep the sign-in even if the computer is switched off abruptly.
    session.defaultSession.cookies.on("changed", () => void session.defaultSession.cookies.flushStore().catch(() => {}));
    menu();
    open();
  });
}
