/** A live build was made for /app/ while the shipped nginx file serves the screens at /: a new live site opened blank. */
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { expect, it } from 'vitest';

const FRONTEND = path.resolve(__dirname, '../..');
const ASK = `import { resolveConfig } from 'vite';
const config = await resolveConfig(JSON.parse(process.argv[1]), 'build', 'production');
process.stdout.write('BASE ' + config.base);`;

/** What `npm run build` would be made for, or why it stops. In a Node of its own (esbuild refuses jsdom); nothing is built. */
function build(asked: { base?: string } = {}, env: Record<string, string> = {}) {
  const run = spawnSync(process.execPath, ['--input-type=module', '-e', ASK, JSON.stringify(asked)],
    { cwd: FRONTEND, encoding: 'utf-8', env: { ...process.env, DATA_SET_KIND: 'live', ...env } });
  return { base: /BASE (.*)$/.exec(run.stdout)?.[1], stopped: run.status !== 0, why: run.stderr };
}

it('a production build is made for the path the shipped nginx file serves', () => {
  const nginx = fs.readFileSync(path.join(FRONTEND, '../backend/tools/deploy/nginx/webclerk3.conf'), 'utf-8');
  const served = /^\s*location (\S+)\s*\{ try_files \$uri \/index\.html; \}/m.exec(nginx)?.[1];
  expect(served).toBe('/');
  const made = build();
  expect(made.why).toBe('');
  expect(made.base).toBe(served);
}, 30_000);

it.each(['/app/', './'])('a build asked for %s stops', (base) => {
  const made = build({ base });
  expect(made.stopped).toBe(true);
  expect(made.why).toMatch(/--base is .*served at the root/);
}, 30_000);

it('a VITE_BASE_PATH left in the environment stops the build, and / is let pass', () => {
  expect(build({}, { VITE_BASE_PATH: '/app/' }).why).toContain('VITE_BASE_PATH is "/app/"');
  expect(build({}, { VITE_BASE_PATH: '/' }).base).toBe('/');
}, 30_000);
