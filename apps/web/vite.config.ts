import react from "@vitejs/plugin-react";
import { loadEnv } from "vite";
import { defineConfig } from "vitest/config";

export default defineConfig(({ mode }) => {
  const config = loadEnv(mode, ".", "RECURSION_API_PORT");
  const rawPort = config.RECURSION_API_PORT || "8000";
  const port = Number(rawPort);
  if (!/^\d+$/.test(rawPort) || port < 1 || port > 65535) {
    throw new Error("RECURSION_API_PORT must be an integer from 1 to 65535.");
  }
  const target = `http://127.0.0.1:${port}`;
  return {
    plugins: [react()],
    build: mode === "local-compose" ? {
      outDir: "../../.local/web-local-build",
      rollupOptions: {
        output: {
          inlineDynamicImports: true,
          entryFileNames: "app.js",
          assetFileNames: (asset) => asset.names.some((name) => name.endsWith(".css")) ? "app.css" : "assets/[name]-[hash][extname]",
        },
      },
      cssCodeSplit: false,
    } : undefined,
    server: {
      proxy: { "/api": target, "/health": target },
    },
    test: {
      environment: "jsdom",
      globals: true,
      setupFiles: ["./src/test/setup.ts"],
    },
  };
});
