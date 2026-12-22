import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Built into the Python package, so `countersign up` serves it with no Node installed.
export default defineConfig({
  plugins: [react()],
  build: { outDir: "../countersign/web/dist", emptyOutDir: true, chunkSizeWarningLimit: 900 },
  server: { port: 5173, proxy: { "/api": { target: "http://127.0.0.1:8765", changeOrigin: false } } },
});
