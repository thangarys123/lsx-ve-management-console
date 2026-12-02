// SPDX-License-Identifier: GPL-2.0-only
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Dev: `LSXMC_API=https://<host> npm run dev` proxies /api to a running LSX-MC (or the dev API on :8444).
const target = process.env.LSXMC_API || "http://127.0.0.1:8444";

export default defineConfig({
  plugins: [react()],
  build: {
    outDir: "dist",
    sourcemap: false,
    chunkSizeWarningLimit: 900,
  },
  server: {
    port: 5173,
    proxy: { "/api": { target, changeOrigin: false, secure: false, ws: true } },
  },
});
