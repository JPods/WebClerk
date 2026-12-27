import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';

/** /accounting named a dashboard no installation has, and showed "not defined in dd_card:base". */
describe('every dashboard page has a dashboard', () => {
  const bundle = JSON.parse(readFileSync('../backend/init-bundle.json', 'utf8'));
  const shipped = Object.keys(bundle.settings.find((s: any) => s.purpose === 'wc:dd_card').config.dashboards);
  it.each(['src/routes/Router.tsx', 'src/routes/protectedRoutesConfig.tsx'])('%s', (file) => {
    const named = [...readFileSync(file, 'utf8').matchAll(/dashboardName="([^"]+)"/g)].map((m) => m[1]);
    expect(named.length).toBeGreaterThan(0);
    expect(named.filter((n) => !shipped.includes(n))).toEqual([]);
  });
});
