import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { existsSync } from "node:fs";

const hasFiles = (...files: string[]) => files.every(file =>
  existsSync(new URL(`./public/sistec-gate/${file}`, import.meta.url)));

export default defineConfig({
  plugins: [react()],
  define: {
    __GATE_SCENES__: JSON.stringify(hasFiles("entry.webp", "exit.webp")),
    __GATE_PHOTOS__: JSON.stringify(hasFiles("in.jpg", "out.jpg", "side.jpg")),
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
