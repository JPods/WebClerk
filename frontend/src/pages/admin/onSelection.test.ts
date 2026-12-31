import { expect, it, vi } from 'vitest';
import { labelsOf, onSelection } from './onSelection';

const refusal = (message: string) => ({ response: { status: 409, data: { success: false, message, error: { code: 'must_be_reversed', details: { status: 'released' } } } } });
const rows = [{ id: 1, ida: 'INV-1' }, { id: 2, ida: 'INV-2' }, { id: 3, ida: '' }, { id: 4, ida: 'INV-4' }];

// Delete Selected and Apply to Selection wrote each refusal to the console: ten invoices set to void, four of them
// journalized, voided six and said nothing of the four (scrub F4, F5).
it('does every row, and lists each refused record with the sentence the server gave', async () => {
  const say = vi.fn();
  const work = vi.fn(async (id: number) => {
    if (id === 2) throw refusal('invoice INV-2 is journalized: make a credit memo for it.');
    if (id === 3) throw refusal('4 of them have since left: receive them back first.');
  });
  const answer = await onSelection([1, 2, 3, 4], labelsOf(rows), 'deleted', work, say);
  expect(work.mock.calls.map(([id]) => id)).toEqual([1, 2, 3, 4]);          // a refusal stops nothing after it
  expect(answer.done).toBe(2);
  expect(say).toHaveBeenCalledTimes(1);
  expect(say).toHaveBeenCalledWith({ type: 'error', message: [
    '2 deleted, 2 not deleted:',
    'INV-2: invoice INV-2 is journalized: make a credit memo for it.',
    '#3: 4 of them have since left: receive them back first.',
  ].join('\n') });
});

it('says how many were done when none was refused, in a message that goes away', async () => {
  const say = vi.fn();
  await onSelection([1, 4], labelsOf(rows), 'deleted', async () => undefined, say);
  expect(say).toHaveBeenCalledWith({ type: 'success', message: '2 deleted.' });
});

it('says so when every row was refused', async () => {
  const say = vi.fn();
  await onSelection([1], labelsOf(rows), 'deleted', async () => { throw refusal('No.'); }, say);
  expect(say).toHaveBeenCalledWith({ type: 'error', message: '0 deleted, 1 not deleted:\nINV-1: No.' });
});

it('leads with the value an Apply to Selection set', async () => {
  const say = vi.fn();
  const work = async (id: number) => { if (id === 2) throw refusal('invoice INV-2 is journalized: it is reversed by a credit memo, not voided.'); };
  await onSelection([1, 2, 4], labelsOf(rows), 'changed', work, say, 'status = void');
  expect(say).toHaveBeenCalledWith({ type: 'error', message:
    'status = void: 2 changed, 1 not changed:\nINV-2: invoice INV-2 is journalized: it is reversed by a credit memo, not voided.' });
  await onSelection([1, 4], labelsOf(rows), 'changed', async () => undefined, say, 'status = void');
  expect(say).toHaveBeenLastCalledWith({ type: 'success', message: 'status = void: 2 changed.' });
});

// Apply to, Publish on the item list said "1 published." for an item that was already published, where the item's own
// Workflow says "Already published ... nothing was changed." (browser walk 2026-12-31, defect 32). The server's answer
// says which it was (item~publish: already_published).
const published = (already: boolean) => ({ id: 1, published: !already, already_published: already });
const wasAlready = (result: any) => result?.already_published === true;

it('counts apart the rows the action found already done, and says nothing was changed on them', async () => {
  const say = vi.fn();
  const answer = await onSelection([1, 2], labelsOf(rows), 'published', async (id) => published(id === 2), say, '', wasAlready);
  expect(answer).toEqual({ done: 1, already: 1, refused: [] });
  expect(say).toHaveBeenCalledWith({ type: 'success', message: '1 published, 1 already published: nothing was changed on it.' });
});

it('one item already published is not said to have been published', async () => {
  const say = vi.fn();
  await onSelection([1], labelsOf(rows), 'published', async () => published(true), say, '', wasAlready);
  expect(say).toHaveBeenCalledWith({ type: 'success', message: '1 already published: nothing was changed on it.' });
  await onSelection([1, 2, 4], labelsOf(rows), 'published', async () => published(true), say, '', wasAlready);
  expect(say).toHaveBeenLastCalledWith({ type: 'success', message: '3 already published: nothing was changed on them.' });
});

it('items published now are said as before', async () => {
  const say = vi.fn();
  await onSelection([1, 2], labelsOf(rows), 'published', async () => published(false), say, '', wasAlready);
  expect(say).toHaveBeenCalledWith({ type: 'success', message: '2 published.' });
});

it('published, already published and refused are each counted, and each refusal is listed', async () => {
  const say = vi.fn();
  const work = async (id: number) => { if (id === 4) throw refusal('publish on a item is done by these roles: admin, production.'); return published(id === 2); };
  await onSelection([1, 2, 4], labelsOf(rows), 'published', work, say, '', wasAlready);
  expect(say).toHaveBeenCalledWith({ type: 'error', message:
    '1 published, 1 already published, 1 not published:\nINV-4: publish on a item is done by these roles: admin, production.' });
});
