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
        target: process.env.VITE_DISPATCH_API_URL || "http://127.0.0.1:8081",
        changeOrigin: true
      }
    }
  }
});
