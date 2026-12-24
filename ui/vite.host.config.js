// Compila l'host di prova usato da tests/test_ui.py.
import { defineConfig } from "vite";

export default defineConfig({
  resolve: { alias: { "@modelcontextprotocol/ext-apps/app-bridge": new URL("node_modules/@modelcontextprotocol/ext-apps/dist/src/app-bridge.js", import.meta.url).pathname } },
  build: {
    outDir: "../tests/host/dist",
    emptyOutDir: true,
    lib: { entry: "../tests/host/host.ts", formats: ["iife"], name: "TestHost", fileName: () => "host.js" },
  },
});
