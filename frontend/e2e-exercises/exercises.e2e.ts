/**
 * Every active exercise in the database, clicked through as a person does it, by an admin and by
 * ordinary roles, one after another on the same data: each `expect` must come true on the screen,
 * nothing may post, release or send, each run leaves one new record, and the last dialog opens it.
 * A role that may not make that record is told so and nothing is made. A field that is renamed,
 * or an item the demo data lost, fails here before it lands.
 */
import { test, expect, type APIRequestContext, type Page } from '@playwright/test';

interface Step { title: string; point?: string; button?: string; print?: string; show?: string; expect?: unknown[] }
interface Script { id: number; ida: string; config: { start: { model: string }; steps: Step[] } }

/** Signs the page in (its cookie), and keeps the access token for the test's own reads. */
let access = '';
const signIn = async (page: Page, role: string) => {
  const res = await page.request.post('/wcapi/login/', {
    data: { email: `exercises-${role}@test.internal`, password: process.env.WC_EXERCISE_PASSWORD } });
  expect(res.status(), `sign in as ${role}`).toBe(200);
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

/** How many records of the model there are. */
const count = async (request: APIRequestContext, model: string): Promise<number> => {
  const { total: n } = await get(request, `${model}/?limit=1`);   // its `count` is this page's rows
  expect(typeof n, `the count of ${model}`).toBe('number');
  return n;
};

const phase = (page: Page, ...of: string[]) =>
  expect(page.locator('[data-wc="exercise"]')).toHaveAttribute('data-phase', new RegExp(`^(${of.join('|')})$`), { timeout: 30_000 });

/** May this role make the record? As the model's definition in this data says. */
let mayCreate: Record<string, Record<string, boolean>> = {};
test.beforeAll(async ({ browser }) => {
  const page = await browser.newPage();
  await signIn(page, 'admin');
  mayCreate = {};
  for (const { config } of await scripts(page.request)) {
    const [definition] = (await get(page.request, `setting/?purpose=wc:model&parent_model=${config.start.model}&limit=1`)).results;
    mayCreate[config.start.model] = Object.fromEntries(Object.entries<any>(definition.config.access.roles).map(([role, block]) => [role, !!block.create]));
  }
  await page.close();
});

for (const role of process.env.WC_EXERCISE_ROLES!.split(' ')) {
  test(`every exercise, as ${role}`, async ({ page }) => {
    await signIn(page, role);
    const all = await scripts(page.request);
    expect(all.length).toBeGreaterThan(0);
    test.setTimeout(all.length * 90_000);
    const forbidden: string[] = [];
    page.on('request', (r) => {
      // An edit hold is let go with /<model>/<id>/release/ too, with no body; releasing a document has no such command.
      if (/\/(journalize|unjournalize|pay|refund|ship|complete|to_\w+|email|send)\/$/.test(new URL(r.url()).pathname)) forbidden.push(r.url());
    });
    for (const script of all) {
      await test.step(script.ida, () => run(page, script, mayCreate[script.config.start.model][role] === true));
    }
    expect(forbidden, 'nothing posts, pays, ships or sends').toEqual([]);
  });
}

async function run(page: Page, script: Script, allowed: boolean) {
  const { model } = script.config.start;
  const said = page.locator('[data-wc="exercise-said"]');
  await page.goto('/flight-simulator');
  if (!allowed) {
    await page.locator(`[data-wc="exercise-${script.ida}"]`).click();
    await expect(said).toContainText(`makes ${model} records, and your role may not create them. Nothing was made.`);
    await expect(page.locator('[data-wc="exercise"]')).toHaveCount(0);
    return;
  }
  const records = await count(page.request, model), journal = await count(page.request, 'gl_journal');
  await page.locator(`[data-wc="exercise-${script.ida}"]`).click();
  const dialog = page.locator('[data-wc="exercise-dialog"]');
  let ida = '';
  for (const [n, step] of script.config.steps.entries()) {
    await phase(page, 'ask');
    ida = /(\S+) is kept\./.exec(await page.locator('[data-wc="exercise"]').innerText())![1];
    await expect(dialog).toContainText(step.title);
    if (step.point || step.button) {
      const point = page.locator('[data-fs-point]');
      await expect(point).toHaveCount(1);
      await expect(point).toBeInViewport();
      await dialog.locator('[data-wc="exercise-understood"]').click();
      if (!step.expect) continue;                // it goes to the next step by itself
      await phase(page, 'done', 'stopped');
      await expect(dialog.locator('[role="alert"]')).toHaveCount(0);
      await expect(dialog.locator('[data-wc="exercise-reading"][data-met="true"]')).toHaveCount(step.expect.length);
      if (step.show === 'journal_preview') await expect(dialog.locator('[data-wc="exercise-entry"]')).toContainText('Not posted');
    }
    if (step.print) {
      const [printed] = await Promise.all([page.waitForEvent('popup'), dialog.locator('[data-wc="exercise-preview"]').click()]);
      await expect(printed.locator('body')).toContainText(ida);
      await printed.close();
    }
    if (n < script.config.steps.length - 1) await dialog.locator('[data-wc="exercise-next"]').click();
  }
  await expect(dialog.locator('[data-wc="exercise-made"]')).toContainText(`${model} ${ida} stays in the demo data`);
  expect(await count(page.request, model), 'one new record').toBe(records + 1);
  expect(await count(page.request, 'gl_journal'), 'nothing is posted').toBe(journal);
  await dialog.locator('[data-wc="exercise-open"]').click();
  await expect(page).toHaveURL(new RegExp(`/${model}/\\d+$`));
  await expect(page.locator(`[data-wc="${model}-detail"]`)).toContainText(ida);
  await expect(page.locator('[data-wc="exercise"]')).toHaveCount(0);
}

test('a field that is not on the form stops the exercise and is named', async ({ page }) => {
  await signIn(page, 'admin');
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
  await expect(page.locator('[data-wc="exercise-said"]')).toContainText('Made invoice');
});
