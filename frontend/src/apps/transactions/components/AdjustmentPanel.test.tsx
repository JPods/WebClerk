import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({ runCommand: vi.fn(), searchItems: vi.fn() }));
const dispatch = vi.hoisted(() => vi.fn());
vi.mock('@/api/wcapi', async (real) => ({ ...(await real<object>()), ...api }));
vi.mock('react-redux', async (real) => ({ ...(await real<object>()), useDispatch: () => dispatch }));
import AdjustmentPanel from './AdjustmentPanel';
import { formOfRecord } from '@/utils/formOfRecord';
import layouts from '../../../../../backend/apps/core/layouts/layouts.json';

// The columns are the shipped form's own.
const form = (layouts as any).workorder.form.adjustment;
const sectionConfig = form.sections.find((s: any) => s.content === 'adjustment').config;
const line = { id: 5, line_type: 'restate', item: { item_id: 3, ida_item: 'BIKE', description: 'Bike' },
  adjustment: { on_hand: 10, cost: 4, new_quantity: 7, change: null, new_cost: null, reason: 'count', account: '' } };
const ctx = (more = {}) => ({ modelName: 'workorder', recordId: 9, data: { id: 9, version: 1, status: 'planned', lines: [line] }, isEditing: false,
  onFieldChange: vi.fn(), onRefresh: vi.fn(), ensureWindow: vi.fn(), sectionConfig, ...more }) as any;
const answer = { accounts: [{ account: '1200-inventory', name: 'Inventory', debit: 0, credit: 12 }, { account: '5300-scrap_shrinkage', name: 'Shrinkage', debit: 12, credit: 0 }],
  debits: 12, credits: 12, missing: [], stamp: 'abc', may_post: true };

beforeEach(() => { api.runCommand.mockReset(); api.searchItems.mockReset(); dispatch.mockReset(); });

it('shows the dollars the server worked out and completes exactly those', async () => {
  vi.spyOn(window, 'confirm').mockReturnValue(true);
  api.runCommand.mockResolvedValueOnce(answer).mockResolvedValueOnce({ adjustment: { posted: true } });
  const c = ctx();
  render(<AdjustmentPanel ctx={c} />);
  expect((screen.getByText('Complete') as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(screen.getByText('Preview'));
  await screen.findByText('5300-scrap_shrinkage');
  expect(screen.getAllByText('12.00')).toHaveLength(2);
  fireEvent.click(screen.getByText('Complete'));
  await waitFor(() => expect(c.onRefresh).toHaveBeenCalled());
  expect(api.runCommand.mock.calls).toEqual([['workorder', 9, 'adjustment_preview'], ['workorder', 9, 'complete', { stamp: 'abc' }]]);
});

it('says what is missing, and does not complete then', async () => {
  api.runCommand.mockResolvedValueOnce({ ...answer, missing: ['Line 1 (BIKE): say why.'] });
  render(<AdjustmentPanel ctx={ctx()} />);
  fireEvent.click(screen.getByText('Preview'));
  await screen.findByText(/say why/);
  expect((screen.getByText('Complete') as HTMLButtonElement).disabled).toBe(true);
});

it('writes an edit, a blank and a new item into the form for its one save', async () => {
  const c = ctx({ isEditing: true });
  render(<AdjustmentPanel ctx={c} />);
  fireEvent.change(screen.getByLabelText('new_cost BIKE'), { target: { value: '5' } });
  expect(c.onFieldChange.mock.calls[0][1][0]).toMatchObject({ id: 5, _dirty: true, adjustment: { new_cost: '5', new_quantity: 7 } });
  fireEvent.change(screen.getByLabelText('new_quantity BIKE'), { target: { value: '' } });
  expect(c.onFieldChange.mock.calls[1][1][0].adjustment.new_quantity).toBeNull();
  api.searchItems.mockResolvedValue({ results: [{ id: 4, ida: 'BELL', name: 'Bell' }] });
  const box = screen.getByPlaceholderText(/Add an item/);
  fireEvent.change(box, { target: { value: 'bell' } });
  fireEvent.keyDown(box, { key: 'Enter' });
  fireEvent.click(await screen.findByText('BELL — Bell'));
  expect(c.onFieldChange.mock.calls[2][1][1]).toMatchObject({ _new: true, line_type: 'restate', item: { item_id: 4 } });
});

// With detail.auto_edit, the default, the form is in edit when it opens and again after each save. Preview and
// Complete were off while editing, so nobody could use them (scrub F2, 2026-12-29). Unsaved edits are what they wait for.
it('previews and completes while the form is in edit, once nothing is unsaved', async () => {
  vi.spyOn(window, 'confirm').mockReturnValue(true);
  api.runCommand.mockResolvedValueOnce(answer).mockResolvedValueOnce({ adjustment: { posted: true } });
  const c = ctx({ isEditing: true, hasChanges: false });
  render(<AdjustmentPanel ctx={c} />);
  expect(screen.queryByText(/Save, then preview/)).toBeNull();
  expect((screen.getByText('Preview') as HTMLButtonElement).disabled).toBe(false);
  fireEvent.click(screen.getByText('Preview'));
  await screen.findByText('5300-scrap_shrinkage');
  expect((screen.getByText('Complete') as HTMLButtonElement).disabled).toBe(false);
  fireEvent.click(screen.getByText('Complete'));
  await waitFor(() => expect(c.onRefresh).toHaveBeenCalled());
  expect(api.runCommand.mock.calls[1]).toEqual(['workorder', 9, 'complete', { stamp: 'abc' }]);
});

it('waits for a save while an edit is unsaved, and says so', async () => {
  api.runCommand.mockResolvedValueOnce(answer);
  const view = render(<AdjustmentPanel ctx={ctx({ isEditing: true, hasChanges: false })} />);
  fireEvent.click(screen.getByText('Preview'));
  await screen.findByText('5300-scrap_shrinkage');
  view.rerender(<AdjustmentPanel ctx={ctx({ isEditing: true, hasChanges: true })} />);
  expect(screen.getByText(/Save, then preview/)).toBeTruthy();
  expect((screen.getByText('Preview') as HTMLButtonElement).disabled).toBe(true);
  expect((screen.getByText('Complete') as HTMLButtonElement).disabled).toBe(true);
  // The save moves the record's version: what was previewed is no longer what is stored.
  view.rerender(<AdjustmentPanel ctx={ctx({ isEditing: true, hasChanges: false, data: { id: 9, version: 2, status: 'planned', lines: [line] } })} />);
  expect(screen.queryByText('5300-scrap_shrinkage')).toBeNull();
  expect((screen.getByText('Preview') as HTMLButtonElement).disabled).toBe(false);
  expect((screen.getByText('Complete') as HTMLButtonElement).disabled).toBe(true);
});

it('is the form an adjustment opens in at its own address, and no other workorder does', () => {
  const lines = [{ line_type: 'restate' }];
  expect(formOfRecord('workorder', { kind: 'count', lines })).toBe('adjustment');
  expect(formOfRecord('workorder', { kind: 'count', lines: [{ line_type: 'count' }] })).toBeUndefined();
  expect(formOfRecord('workorder', { kind: 'production', lines: [] })).toBeUndefined();
  // Before it has a line, its mark says so; a mark does not turn a count that has count lines into one.
  expect(formOfRecord('workorder', { kind: 'count', lines: [], config: { adjustment: {} } })).toBe('adjustment');
  expect(formOfRecord('workorder', { kind: 'count', lines: [], config: {} })).toBeUndefined();
  expect(formOfRecord('workorder', { kind: 'count', lines: [{ line_type: 'count' }], config: { adjustment: {} } })).toBeUndefined();
  expect(formOfRecord('order', { lines })).toBeUndefined();
});
