const { contextBridge } = require("electron");

contextBridge.exposeInMainWorld("hospitalDesktop", {
  platform: process.platform,
  dispatchApiUrl: process.env.VITE_DISPATCH_API_URL || "http://127.0.0.1:8081"
});
