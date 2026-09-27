import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// 开发时把 /api 与 /ws 代理到后端（默认 127.0.0.1:8077），生产由 Nginx 转发
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": "http://127.0.0.1:8077",
      "/ws": { target: "ws://127.0.0.1:8077", ws: true },
    },
  },
  build: {
    outDir: "dist",
  },
});
