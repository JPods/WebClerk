/** The Kanban card window saves each change as it is made. A change the server refuses is sent once: it was sent again
 *  about every 0.4 seconds until the window closed (55 PUTs answered 403; live walk 2027-01-01, N17). The refusal is
 *  shown, and the change goes again only when the person changes something or presses Save. */
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';

const WHY = 'You can only change action records assigned to you.';
const api = vi.hoisted(() => ({ getRecord: vi.fn(), getRecords: vi.fn(), saveRecord: vi.fn(), getModelNames: vi.fn() }));
const dispatch = vi.hoisted(() => vi.fn());
vi.mock('@/api/wcapi', async (real) => ({ ...(await real() as object), ...api }));
vi.mock('@/store/hooks', () => ({ useAppSelector: (f: any) => f({ auth: { user: { id: 9, is_portal: true } }, company: {} }) }));
vi.mock('react-redux', async (real) => ({ ...(await real() as object), useDispatch: () => dispatch }));
vi.mock('@/apps/common/components/panels/ContactPanel', () => ({ ContactPanel: () => null, normalizeRefsLinksContact: () => [] }));
vi.mock('../panelRegistry', () => ({ renderPanel: () => null }));

import { DynamicDetail, type DynamicDetailActions } from '../DynamicDetail';

const layout = { rows: [{ fields: ['priority', 'difficulty'], cols: 2 }] };
const actionsRef: { current: DynamicDetailActions | null } = { current: null };
/** Time passes in short steps, so that React draws between them as it does in a browser. */
const wait = async (ms: number) => {
  for (let gone = 0; gone < ms; gone += 50) await act(async () => { await vi.advanceTimersByTimeAsync(50); });
};
const choose = (n: number, value: string) => fireEvent.change(screen.getAllByRole('combobox')[n], { target: { value } });

beforeEach(async () => {
  vi.useFakeTimers();
  dispatch.mockReset();
  api.getRecord.mockReset().mockImplementation(async () => ({ record: { id: 41, priority: 1, difficulty: 1, refs: { links: {} } } }));
  api.getRecords.mockReset().mockResolvedValue({ results: [] });
  api.getModelNames.mockReset().mockResolvedValue({ model_names: [] });
  // The answer takes a moment, as a server's does: the window shows "saving…" meanwhile, and its end is what sent it again.
  api.saveRecord.mockReset().mockImplementation(() => new Promise((_, refuse) => setTimeout(() =>
    refuse({ message: 'Request failed with status code 403', response: { status: 403, data: { message: WHY } } }), 100)));
  render(<MemoryRouter><DynamicDetail modelName="action" recordId={41} layout={layout} hideToolbar autoSave actionsRef={actionsRef} /></MemoryRouter>);
  await wait(50);
});
afterEach(() => { cleanup(); vi.useRealTimers(); });

it('is sent once, and the server\'s sentence is shown', async () => {
  choose(0, '3');
  await wait(20_000);
  expect(api.saveRecord).toHaveBeenCalledTimes(1);
  expect(dispatch).toHaveBeenCalledTimes(1);
  expect(dispatch.mock.calls[0][0].payload.message).toBe(WHY);
  expect(screen.getByText(`not saved: ${WHY}`)).toBeTruthy();
});

it('is not sent again by leaving a field', async () => {
  choose(0, '3');
  await wait(5_000);
  fireEvent.blur(screen.getAllByRole('combobox')[0]);
  await wait(5_000);
  expect(api.saveRecord).toHaveBeenCalledTimes(1);
});

it('is not sent a second time by leaving the field while the first is still out', async () => {
  choose(0, '3');
  await wait(350);
  expect(screen.getByText('saving…')).toBeTruthy();
  fireEvent.blur(screen.getAllByRole('combobox')[0]);
  await wait(5_000);
  expect(api.saveRecord).toHaveBeenCalledTimes(1);
});

// The server took the save but not a field the role may not change: the window said "saved" and the box went back without
// a word (live test 2027-01-01).
it('a field the server did not save is named, in the window and as the record\'s form says it', async () => {
  const NOT = 'Not saved: difficulty. The rep role may not change it; an admin can.';
  api.saveRecord.mockReset().mockResolvedValue({ record: { id: 41 }, messages: [NOT] });
  choose(1, '8');
  await wait(2_000);
  expect(api.saveRecord).toHaveBeenCalledTimes(1);
  expect((screen.getAllByRole('combobox')[1] as HTMLSelectElement).value).toBe('1');
  expect(screen.getByText((words) => words.startsWith('saved ') && words.endsWith(NOT))).toBeTruthy();
  expect(dispatch.mock.calls.map(([a]) => a.payload.message)).toEqual([`action saved. ${NOT}`]);
});

it('an automatic save with nothing to say is not announced', async () => {
  api.saveRecord.mockReset().mockResolvedValue({ record: { id: 41 }, messages: [] });
  choose(1, '8');
  await wait(2_000);
  expect(dispatch).not.toHaveBeenCalled();
});

it('is sent again when the person changes something, and when they press Save', async () => {
  choose(0, '3');
  await wait(5_000);
  choose(0, '4');
  await wait(5_000);
  expect(api.saveRecord).toHaveBeenCalledTimes(2);
  await act(async () => { actionsRef.current!.save(); });
  await wait(5_000);
  expect(api.saveRecord).toHaveBeenCalledTimes(3);
});
