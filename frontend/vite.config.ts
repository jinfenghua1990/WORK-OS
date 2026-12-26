import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import path from "node:path";

export default defineConfig(({ command }) => {
  // Dev server must target the local 8086 backend by default; set WORK_OS_API_TARGET
  // explicitly only when intentionally proxying to a remote environment.
  const apiTarget = process.env.WORK_OS_API_TARGET ?? "http://127.0.0.1:8086";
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
        target: apiTarget,
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: "dist",
    emptyOutDir: true,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (!id.includes("node_modules")) return;
          if (id.includes("antd") || id.includes("@ant-design") || id.includes("rc-")) return "antd-vendor";
          if (id.includes("react-dom") || id.includes("react-router") || id.includes("/react/")) return "react-vendor";
          if (id.includes("mammoth")) return "mammoth-vendor";
        },
      },
    },
  },
  };
});
