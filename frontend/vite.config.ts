import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { existsSync } from "node:fs";

export default defineConfig({
  plugins: [react()],
  define: {
    __GATE_PHOTOS__: JSON.stringify(["entry", "exit"].every((view) =>
      existsSync(new URL(`./public/sistec-${view}.webp`, import.meta.url)))),
  },
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8000",
        changeOrigin: true,
      },
      "/phone": {
        target: "http://127.0.0.1:8000",
        changeOrigin: true,
      },
    },
  },
});
