import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In development the UI and the API share one origin: Vite forwards API paths to FastAPI.
// 127.0.0.1, not localhost: on this Windows machine localhost resolves to IPv6 first.
const API = "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    proxy: {
      "/v1": API,
      "/health": API,
    },
  },
});
