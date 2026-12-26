import { defineConfig } from "vite";

export default defineConfig({
  base: "/",
  build: {
    target: "es2020",
    minify: "esbuild",
    assetsInlineLimit: 4096
  },
  server: {
    proxy: {
      "/api": {
        target: process.env.VOICE_AGENT_URL || "http://127.0.0.1:8080",
        changeOrigin: true
      }
    }
  }
});
