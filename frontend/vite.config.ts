import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import path from "node:path";

export default defineConfig(({ command }) => {
  const builtAt = command === "build" ? new Date() : null;
  const shanghai = builtAt ? new Date(builtAt.getTime() + 8 * 3600000).toISOString() : null;
  const metadata = { version: shanghai ? shanghai.slice(0, 10).replaceAll("-", ".") + "." + shanghai.slice(11, 19).replaceAll(":", "") : null, built_at: builtAt?.toISOString() ?? null };
  return {
  define: { __WORKOS_BUILD_VERSION__: JSON.stringify(metadata.version) },
  plugins: [react(), { name: "workos-build-metadata", generateBundle() { this.emitFile({ type: "asset", fileName: "workos-build.json", source: JSON.stringify(metadata) }); } }],
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "src"),
    },
  },
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8380",
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: "dist",
    emptyOutDir: true,
  },
  };
});
