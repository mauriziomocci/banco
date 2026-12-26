// The only things the page can ask the application. Everything else goes through the server.
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("banco", {
  pickFolder: () => ipcRenderer.invoke("pick-folder"),
});
