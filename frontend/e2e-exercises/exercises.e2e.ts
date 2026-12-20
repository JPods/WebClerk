/**
 * Every active exercise in the database, clicked through as a person does it: each `expect` must
 * come true on the screen, nothing may post, release or send, and after Close the stock, the
 * customer's figures, the ledger and the journal are what they were. A field that is renamed, or
 * an item the demo data lost, fails here before it lands.
 */
import { test, expect, type APIRequestContext, type Page } from '@playwright/test';

interface Step { title: string; point?: string; button?: string; print?: string; show?: string; expect?: unknown[] }
interface Script { id: number; ida: string; config: { start: { model: string; values: unknown }; steps: Step[] } }

/** Signs the page in (its cookie), and keeps the access token for the test's own reads. */
let access = '';
const signIn = async (page: Page) => {
  const res = await page.request.post('/wcapi/login/', {
    data: { email: process.env.WC_EXERCISE_EMAIL, password: process.env.WC_EXERCISE_PASSWORD } });
  expect(res.status(), 'sign in').toBe(200);
  access = (await res.json()).data.access;
};

async function get(request: APIRequestContext, path: string): Promise<any> {
  const res = await request.get(`/wcapi/${path}`, { headers: { Authorization: `Bearer ${access}` } });
  expect(res.status(), path).toBe(200);
  return (await res.json()).data;
}

const scripts = async (request: APIRequestContext): Promise<Script[]> =>
  ((await get(request, 'setting/?purpose=wc:console&is_active=true&limit=100')).results as Script[])
    .filter((s: any) => s.config?.kind === 'exercise');

/** The records a script names: {model, ida} anywhere in its values. */
function named(values: unknown): { model: string; ida: string }[] {
  if (Array.isArray(values)) return values.flatMap(named);
  if (!values || typeof values !== 'object') return [];
  const keys = Object.keys(values).sort().join();
  return keys === 'ida,model' ? [values as { model: string; ida: string }] : Object.values(values).flatMap(named);
}

/** What must be put back: the figures of every named record, and how much the ledgers hold. */
async function books(request: APIRequestContext, script: Script): Promise<Record<string, unknown>> {
  const out: Record<string, unknown> = {};
  for (const { model, ida } of named(script.config.start.values)) {
    const found = (await get(request, `${model}/?ida=${encodeURIComponent(ida)}&limit=2`)).results;
    expect(found.length, `${model} ${ida} in the demo data`).toBe(1);
    const { record } = await get(request, `${model}/${found[0].id}/`);
    // dt_computed says when the figures were last worked out, not what they are.
    out[`${model} ${ida}`] = JSON.parse(JSON.stringify({ quantity: record.quantity, financial: record.financial },
      (key, value) => (key === 'dt_computed' ? undefined : value)));
  }
  for (const model of ['gl_journal', 'ledger', script.config.start.model]) {
    const listed = await get(request, `${model}/?limit=1`);
    expect(typeof listed.count, `the count of ${model}`).toBe('number');
    out[model] = listed.count;
  }
  return out;
}

const phase = (page: Page, ...of: string[]) =>
  expect(page.locator('[data-wc="exercise"]')).toHaveAttribute('data-phase', new RegExp(`^(${of.join('|')})$`), { timeout: 30_000 });

test('every exercise does what it says and puts the books back', async ({ page }) => {
  await signIn(page);
  const all = await scripts(page.request);
  expect(all.length).toBeGreaterThan(0);
  test.setTimeout(all.length * 90_000);
  const forbidden: string[] = [];
  page.on('request', (r) => {
    // An edit hold is let go with /<model>/<id>/release/ too, with no body; releasing a document has no such command.
    if (/\/(journalize|unjournalize|pay|refund|ship|complete|to_\w+|email|send)\/$/.test(new URL(r.url()).pathname)) forbidden.push(r.url());
  });

  for (const script of all) {
    await test.step(script.ida, async () => {
      const before = await books(page.request, script);
      await page.goto('/flight-simulator');
      await page.locator(`[data-wc="exercise-${script.ida}"]`).click();
      for (const [n, step] of script.config.steps.entries()) {
        await phase(page, 'ask');
        const dialog = page.locator('[data-wc="exercise-dialog"]');
        await expect(dialog).toContainText(step.title);
        if (step.point || step.button) {
          const point = page.locator('[data-fs-point]');
          await expect(point).toHaveCount(1);
          await expect(point).toBeInViewport();
          await dialog.locator('[data-wc="exercise-understood"]').click();
          if (step.expect) {
            await phase(page, 'done', 'stopped');
            await expect(dialog.locator('[role="alert"]')).toHaveCount(0);
            await expect(dialog.locator('[data-wc="exercise-reading"][data-met="true"]')).toHaveCount(step.expect.length);
            if (step.show === 'journal_preview') await expect(dialog.locator('[data-wc="exercise-entry"]')).toContainText('Not posted');
          } else continue;                       // it goes to the next step by itself
        }
        if (step.print) {
          const [printed] = await Promise.all([page.waitForEvent('popup'), dialog.locator('[data-wc="exercise-preview"]').click()]);
          const name = /(\S+) is deleted when you close/.exec(await page.locator('[data-wc="exercise"]').innerText())![1];
          await expect(printed.locator('body')).toContainText(name);
          await printed.close();
        }
        if (n < script.config.steps.length - 1) await dialog.locator('[data-wc="exercise-next"]').click();
      }
      await page.locator('[data-wc="exercise-dialog"] [data-wc="exercise-close"]').click();
      await expect(page.locator('[data-wc="exercise-said"]')).toContainText(`Deleted ${script.config.start.model}`);
      await expect(page.locator('[data-wc="exercise-said"]')).not.toContainText('still there');
      expect(await books(page.request, script)).toEqual(before);
    });
  }
  expect(forbidden, 'nothing posts, pays, ships or sends').toEqual([]);
});

test('a field that is not on the form stops the exercise and is named', async ({ page }) => {
  await signIn(page);
  await page.route(/\/wcapi\/setting\/\?.*purpose=wc/, async (route) => {
    const res = await route.fetch();
    await route.fulfill({ response: res, body: (await res.text()).replaceAll('lines[0].quantity.active', 'lines[0].quantity.renamed') });
  });
  await page.goto('/flight-simulator');
  await page.locator('[data-wc="exercise-create-invoice"]').click();
  await phase(page, 'ask');
  await page.locator('[data-wc="exercise-next"]').click();
  await phase(page, 'stopped');
  await expect(page.locator('[data-wc="exercise-dialog"] [role="alert"]')).toContainText('lines[0].quantity.renamed is not on this form');
  await page.locator('[data-wc="exercise-dialog"] [data-wc="exercise-close"]').click();
  await expect(page.locator('[data-wc="exercise-said"]')).toContainText('Deleted invoice');
});
