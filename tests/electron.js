// The application of the desktop run by node, with a pretended Electron: prints what it launches
// when its window comes to the front. Used by test_desktop.py.
const Module = require("node:module"), events = {}, launched = [];
const anything = () => new Proxy(function () {}, { get: (_, name) => name === "then" ? undefined : anything(), apply: () => anything() });
class BrowserWindow { constructor() { return new Proxy(this, { get: (_, name) => name === "on" ? (what, act) => { events[what] = act; } : anything() }); } }
BrowserWindow.getAllWindows = () => [];
const app = { getPath: () => process.env.HOME, requestSingleInstanceLock: () => true, on() {}, quit() {}, setName() {}, whenReady: () => Promise.resolve() };
const child = { spawn: (_, [command]) => { launched.push(command); return { stdout: { on() {} }, stderr: { on() {} }, on: (what, act) => what === "exit" && act(0) }; } };
const real = Module._load;
Module._load = (name, ...rest) => name === "electron" ? { app, BrowserWindow, Menu: anything(), dialog: anything(), ipcMain: anything(), screen: { getAllDisplays: () => [] }, session: anything(), shell: anything() }
  : name === "node:child_process" ? child : real(name, ...rest);
globalThis.fetch = () => process.env.ANSWERS ? Promise.resolve({}) : Promise.reject(new Error("refused"));
require(process.env.MAIN);
setTimeout(() => {
  launched.length = 0;
  const now = Date.now; Date.now = () => now() + 60000;
  events.focus();
  setTimeout(() => { console.log(JSON.stringify(launched)); process.exit(0); }, 50);
}, 100);
