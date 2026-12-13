import react from "@vitejs/plugin-react";
import { loadEnv } from "vite";
import { defineConfig } from "vitest/config";

function parsePort(raw: string | undefined, fallback: string, name: string): number {
  const value = raw || fallback;
  const parsed = Number(value);
  if (!/^\d+$/.test(value) || parsed < 1 || parsed > 65535) {
    throw new Error(`${name} must be an integer from 1 to 65535.`);
  }
  return parsed;
}

export default defineConfig(({ mode }) => {
  const prefixes = ["RECURSION_API_", "RECURSION_WEB_"];
  const localConfig = loadEnv(mode, ".", prefixes);
  const rootConfig = loadEnv(mode, "../..", prefixes);
  const port = parsePort(
    localConfig.RECURSION_API_PORT || rootConfig.RECURSION_API_PORT,
    "18000",
    "RECURSION_API_PORT",
  );
  const webPort = parsePort(
    localConfig.RECURSION_WEB_PORT || rootConfig.RECURSION_WEB_PORT,
    "5175",
    "RECURSION_WEB_PORT",
  );
  const rawHost =
    localConfig.RECURSION_API_HOST ||
    rootConfig.RECURSION_API_HOST ||
    "127.0.0.1";
  const apiHost = rawHost === "localhost" ? "localhost" : "127.0.0.1";
  const target = `http://${apiHost}:${port}`;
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
      // Test files aren't in the browser module graph. A test edit otherwise
      // triggers a full page reload and discards unsaved planner responses.
      watch: mode === "test" ? undefined : {
        ignored: ["**/*.test.*", "**/*.spec.*", "**/__tests__/**"],
      },
      host: "127.0.0.1",
      port: webPort,
      proxy: { "/api": target, "/health": target, "/_local": target },
    },
    test: {
      environment: "jsdom",
      globals: true,
      setupFiles: ["./src/test/setup.ts"],
    },
  };
});
