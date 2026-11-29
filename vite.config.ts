import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const engine = process.env.RAYOPTICS_API_TARGET || "http://127.0.0.1:8766";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": engine,
    },
  },
  preview: {
    port: 4173,
    proxy: {
      "/api": engine,
    },
  },
});
