/**
 * The standalone replay viewer's build: a second entry, replay.html, into
 * dist-replay/ with a relative base, so the directory deploys at a domain
 * root or under any subdirectory without rebuilding. `vite build --config
 * vite.replay.config.ts --base /replay/` sets an absolute base instead for
 * those who want one. The site's build (vite.config.ts) is untouched.
 */
import { resolve } from "node:path";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  base: "./",
  // The site's public files (interviews, statistics) are not the viewer's
  publicDir: false,
  build: {
    outDir: "dist-replay",
    emptyOutDir: true,
    rollupOptions: {
      input: resolve(__dirname, "replay.html"),
    },
  },
});
