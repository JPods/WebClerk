import { defineConfig } from "vite";
import { SERVED_AT, servedAtTheRoot } from "./servedAtTheRoot";
import react from "@vitejs/plugin-react";
import svgr from "vite-plugin-svgr";
import path from "path";
import { fileURLToPath } from "url";
import { loadEnv } from "vite";
import fs from "fs";
import { readDataSet } from "./dataSetKind";

// Read package.json version for runtime access
function getAppVersion(): string {
  try {
    const pkg = JSON.parse(fs.readFileSync(path.resolve(__dirname, "package.json"), "utf-8"));
    return pkg.version || "0.0.0";
  } catch { return "0.0.0"; }
}

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  // Load env to display in startup message
  const env = loadEnv(mode, process.cwd(), "");
  // The Django the dev server proxies to. A second checkout (a branch under test) runs its own
  // backend beside the main one: VITE_API_TARGET=http://127.0.0.1:8001 npx vite --port 5174.
  const apiTarget = env.VITE_API_TARGET || "http://127.0.0.1:8000";
  const dataSet = readDataSet(__dirname, process.env, env);     // throws when the kind is missing or unknown

  // Startup banner
  console.log("\n");
  console.log(
    "\x1b[36m%s\x1b[0m",
    "═══════════════════════════════════════════════════════",
  );
  console.log(
    "\x1b[36m%s\x1b[0m",
    `  [React2025] Data Set: ${dataSet.kind} - ${dataSet.name}`,
  );
  console.log("\x1b[36m%s\x1b[0m", "  Proxying API to http://localhost:8000");
  console.log(
    "\x1b[36m%s\x1b[0m",
    "═══════════════════════════════════════════════════════",
  );
  console.log("\n");

  return {
    define: {
      __APP_VERSION__: JSON.stringify(getAppVersion()),
      __DATA_SET__: JSON.stringify({ id: dataSet.kind, name: dataSet.name }),
    },
    base: SERVED_AT,
    build: {
      rollupOptions: {
        output: {
          manualChunks: {
            'vendor-react': ['react', 'react-dom', 'react-router-dom'],
            'vendor-date': ['date-fns'],
          },
        },
      },
    },
    plugins: [
      servedAtTheRoot(env),
      react(),
      svgr({
        svgrOptions: {
          icon: true,
          // This will transform your SVG to a React component
          exportType: "named",
          namedExport: "ReactComponent",
        },
      }),
    ],
    optimizeDeps: {
      include: [
        "react",
        "react-dom",
        "react-router-dom",
      ],
    },
    resolve: {
      alias: [
        { find: "@", replacement: path.resolve(__dirname, "./src") },
        {
          find: /^react-data-table-component$/,
          replacement: path.resolve(
            __dirname,
            "./src/lib/reorderable-data-table.tsx",
          ),
        },
      ],
    },
    server: {
      proxy: {
        "/wcapi": {
          target: apiTarget,
          changeOrigin: true,
        },
        "/api": {
          target: apiTarget,
          changeOrigin: true,
        },
        "/communications": {
          target: apiTarget,
          changeOrigin: true,
        },
        "/tx": {
          target: apiTarget,
          changeOrigin: true,
        },
        // The standalone pages the server itself answers (backend webclerk3_api/urls.py).
        "/tools/contact_paste.html": {
          target: apiTarget,
          changeOrigin: true,
        },
        "/tools/journal_formatter.html": {
          target: apiTarget,
          changeOrigin: true,
        },
        "/media": {
          target: apiTarget,
          changeOrigin: true,
        },
      },
    },
  };
});
