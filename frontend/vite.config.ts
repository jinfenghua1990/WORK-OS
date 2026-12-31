import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import path from "node:path";
import { createHash } from "node:crypto";
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";

function frontendVersion() {
  const digest = createHash("sha256");
  function add(name: string) {
    // Generated fonts and their download manifest vary by build environment.
    if (name === "src/styles/generated-fonts") return;
    const file = path.resolve(__dirname, name);
    if (statSync(file).isDirectory()) {
      for (const child of readdirSync(file).sort()) add(name + "/" + child);
      return;
    }
    const bytes = readFileSync(file);
    const content = /\.(tsx?|jsx?|json|css|py|html|svg|mjs|cjs)$/i.test(name)
      ? bytes.toString("utf8").replace(/\r\n/g, "\n") : bytes;
    digest.update(name + "\0").update(createHash("sha256").update(content).digest());
  }
  for (const file of ["src", "scripts/prepare_fonts.py", "index.html", "package.json", "package-lock.json", "tsconfig.json", "vite.config.ts"]) add(file);
  if (existsSync(path.resolve(__dirname, "public"))) add("public");
  return "web-" + digest.digest("hex").slice(0, 12);
}

export default defineConfig(({ command }) => {
  // Dev server must target the local 8086 backend by default; set WORK_OS_API_TARGET
  // explicitly only when intentionally proxying to a remote environment.
  const apiTarget = process.env.WORK_OS_API_TARGET ?? "http://127.0.0.1:8086";
  const builtAt = command === "build" ? new Date() : null;
  const shanghai = builtAt ? new Date(builtAt.getTime() + 8 * 3600000).toISOString() : null;
  const metadata = { version: shanghai ? shanghai.slice(0, 10).replaceAll("-", ".") + "." + shanghai.slice(11, 19).replaceAll(":", "") : null, built_at: builtAt?.toISOString() ?? null };
  // The update poller still needs a sortable timestamp for older clients.
  const sourceVersion = builtAt ? frontendVersion() : null;
  return {
  define: {
    __WORKOS_BUILD_VERSION__: JSON.stringify(metadata.version),
    __WORKOS_SOURCE_VERSION__: JSON.stringify(sourceVersion),
  },
  plugins: [react(), { name: "workos-build-metadata", generateBundle() { this.emitFile({ type: "asset", fileName: "workos-build.json", source: JSON.stringify({ ...metadata, source_version: sourceVersion }) }); } }],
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
