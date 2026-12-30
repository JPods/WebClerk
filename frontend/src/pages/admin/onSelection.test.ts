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
