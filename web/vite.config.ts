import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      // the web app always talks to "/api"; locally that's the FastAPI dev server
      // 8010, not 8000: Portainer occupies 8000 on this machine
      "/api": { target: "http://localhost:8010", changeOrigin: true, rewrite: (p) => p.replace(/^\/api/, "") },
    },
  },
});
