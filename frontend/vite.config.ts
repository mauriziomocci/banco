import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const server = "http://127.0.0.1:8765";

export default defineConfig(({ command }) => ({
  plugins: [react()],
  base: command === "build" ? "/static/" : "/",
  build: { outDir: "../workbench/web", emptyOutDir: true, license: { fileName: "licenses.md" }, chunkSizeWarningLimit: 1500 },
  server: { proxy: { "/api": server, "/ws": { target: server, ws: true } } },
}));
