import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Version and commit written at build time (single source: pyproject.toml, the build's commit).
const pyproject = readFileSync(resolve(import.meta.dirname, "../pyproject.toml"), "utf8");
const version = /^version = "([^"]+)"/m.exec(pyproject)?.[1] ?? "dev";
const commit = process.env.SCOUT_COMMIT ?? "dev";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  publicDir: resolve(import.meta.dirname, "../images"),
  resolve: { alias: { "@": resolve(import.meta.dirname, "src") } },
  define: {
    __APP_VERSION__: JSON.stringify(version),
    __APP_COMMIT__: JSON.stringify(commit),
  },
  server: {
    port: 4642,
    proxy: { "/api": "http://127.0.0.1:4640" },
  },
});
