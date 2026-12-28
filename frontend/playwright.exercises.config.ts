/**
 * Playwright — every flight-simulator exercise, clicked as a person would (e2e-exercises/).
 * Starts its own servers on its own copy of the demo data (e2e-exercises/server.py); never the
 * running ones.
 *   npm run test:exercises        (WC_PYTHON names the backend's python when it is not backend/venv)
 */
import { randomBytes } from 'node:crypto';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const API_PORT = '8019';
const WEB_PORT = '5177';
const python = process.env.WC_PYTHON || path.resolve(HERE, '../backend/venv/bin/python');

// Logins for this run only, one for each role; the workers read this file again and keep the same one.
process.env.WC_EXERCISE_ROLES ||= 'admin sales agent';
process.env.WC_EXERCISE_PASSWORD ||= randomBytes(16).toString('hex');

export default defineConfig({
  testDir: './e2e-exercises',
  testMatch: '*.e2e.ts',
  timeout: 3 * 60_000,
  workers: 1,
  reporter: [['list']],
  use: { baseURL: `http://localhost:${WEB_PORT}`, viewport: { width: 1500, height: 950 } },
  webServer: [
    {
      command: `"${python}" "${path.join(HERE, 'e2e-exercises/server.py')}"`,
      url: `http://127.0.0.1:${API_PORT}/wcapi/_system_info/`,
      env: { ...process.env as Record<string, string>, WC_EXERCISE_API_PORT: API_PORT },
      reuseExistingServer: false,
      timeout: 5 * 60_000,
      gracefulShutdown: { signal: 'SIGTERM', timeout: 30_000 },
    },
    {
      command: `npx vite --port ${WEB_PORT} --strictPort`,
      url: `http://localhost:${WEB_PORT}`,
      env: { ...process.env as Record<string, string>, VITE_API_TARGET: `http://127.0.0.1:${API_PORT}`, DATA_SET_KIND: 'demo', DATA_SET_NAME: 'exercises browser test' },
      reuseExistingServer: false,
      timeout: 60_000,
    },
  ],
});
