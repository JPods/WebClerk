import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({ getRecord: vi.fn(), getRecords: vi.fn(), searchItems: vi.fn(), wcapiSave: vi.fn() }));
const newRecord = vi.hoisted(() => vi.fn());
vi.mock('@/api/wcapi', async (real) => ({ refusedFrom: (await real<any>()).refusedFrom, ...api, newRecord, readService: vi.fn(), runCommand: vi.fn() }));
const said = vi.hoisted(() => vi.fn());
vi.mock('react-redux', () => ({ useDispatch: () => said }));
const ensureWindow = vi.hoisted(() => vi.fn());
vi.mock('@/context/WindowManagerContext', () => ({ useWindowManager: () => ({ ensureWindow }) }));

vi.mock('@/components/common/DbForm', () => ({ default: (p: any) => <div>{`form ${p.formName} of ${p.modelName} ${p.recordId}`}</div> }));

import WorkOrderWindow from '../WorkOrderWindow';

it('sends a build of -10 as typed, for the server to refuse, and not as 10 (Bill, Q847)', async () => {
  api.getRecord.mockResolvedValue({ id: 7, ida: 'WO-7', kind: 'production', status: 'planned' });
  api.getRecords.mockResolvedValue({ results: [] });
  api.searchItems.mockResolvedValue({ results: [{ id: 3, ida: 'BIKE', name: 'Bike' }] });
  api.wcapiSave.mockResolvedValue({});
  render(<MemoryRouter><WorkOrderWindow recordId={7} /></MemoryRouter>);
  fireEvent.change(await screen.findByPlaceholderText(/Add an item/), { target: { value: 'BIKE' } });
  fireEvent.click(await screen.findByText(/BIKE — Bike/));
  fireEvent.change(screen.getAllByRole('spinbutton')[0], { target: { value: '-10' } });
  fireEvent.click(screen.getByText('Save lines'));
  await waitFor(() => expect(api.wcapiSave).toHaveBeenCalled());
  expect(api.wcapiSave.mock.calls[0][1].lines[0]).toMatchObject({ line_type: 'build', quantity: { active: -10 } });
});

it('shows an inventory adjustment by its own form of the definition (Bill, Q847)', async () => {
  api.getRecord.mockResolvedValue({ id: 8, ida: 'WO-8', kind: 'count', status: 'planned' });
  api.getRecords.mockResolvedValue({ results: [{ id: 1, line_type: 'restate' }] });
  render(<MemoryRouter><WorkOrderWindow recordId={8} /></MemoryRouter>);
  expect(await screen.findByText('form adjustment of workorder 8')).toBeTruthy();
});

// An adjustment with no line yet was told apart only by a flag this window held, so a reload, or its own address,
// showed the count window, whose lines move stock as they save (scrub S1, 2026-12-29). The record says it now.
it('makes an empty workorder an inventory adjustment by marking the record, and shows its form', async () => {
  const empty = { id: 9, ida: 'WO-9', kind: 'count', status: 'planned' };
  // The server's copy carries the mark once it is saved, and not before.
  api.wcapiSave.mockReset().mockResolvedValue({});
  api.getRecord.mockImplementation(async () => (api.wcapiSave.mock.calls.length ? { ...empty, config: { adjustment: {} } } : empty));
  api.getRecords.mockResolvedValue({ results: [] });
  render(<MemoryRouter><WorkOrderWindow recordId={9} /></MemoryRouter>);
  fireEvent.click(await screen.findByText('Make it an inventory adjustment'));
  expect(await screen.findByText('form adjustment of workorder 9')).toBeTruthy();
  expect(api.wcapiSave.mock.calls).toEqual([['workorder', { kind: 'count', config: { adjustment: {} } }, 9]]);
});

it('opens an adjustment that has no line yet in the adjustment form, from the record alone', async () => {
  api.getRecord.mockResolvedValue({ id: 10, ida: 'WO-10', kind: 'count', status: 'planned', config: { adjustment: { reason: '', account: '' } } });
  api.getRecords.mockResolvedValue({ results: [] });
  render(<MemoryRouter><WorkOrderWindow recordId={10} /></MemoryRouter>);
  expect(await screen.findByText('form adjustment of workorder 10')).toBeTruthy();
});

it('keeps a count that has no line in the count window', async () => {
  api.getRecord.mockResolvedValue({ id: 11, ida: 'WO-11', kind: 'count', status: 'planned', config: {} });
  api.getRecords.mockResolvedValue({ results: [] });
  render(<MemoryRouter><WorkOrderWindow recordId={11} /></MemoryRouter>);
  expect(await screen.findByText('Make it an inventory adjustment')).toBeTruthy();
  expect(screen.queryByText(/form adjustment/)).toBeNull();
});

it('starts a new adjustment as a marked record and opens it at its own address', async () => {
  newRecord.mockResolvedValue({ id: 12 });
  api.wcapiSave.mockReset().mockResolvedValue({});
  render(<MemoryRouter><WorkOrderWindow /></MemoryRouter>);
  fireEvent.click(await screen.findByText('Inventory adjustment'));
  await waitFor(() => expect(ensureWindow).toHaveBeenCalledWith('/workorder/12', 'Inventory Adjustment #12'));
  expect(api.wcapiSave.mock.calls).toEqual([['workorder', { kind: 'count', config: { adjustment: {} } }, 12]]);
});

// Browser walk 2026-12-30, defect 29: a scanner types the code and presses Enter before the search answers. Enter
// looked at the matches on screen then, found none, and added nothing without a word.
const production = () => {
  api.getRecord.mockResolvedValue({ id: 7, ida: 'WO-7', kind: 'production', status: 'planned' });
  api.getRecords.mockResolvedValue({ results: [] });
  render(<MemoryRouter><WorkOrderWindow recordId={7} /></MemoryRouter>);
};

it('Enter pressed before the search answers adds the first match when the answer comes', async () => {
  let answer: (value: unknown) => void = () => undefined;
  api.searchItems.mockReset().mockImplementation(() => new Promise((resolve) => { answer = resolve; }));
  production();
  const box = await screen.findByPlaceholderText(/Add an item/) as HTMLInputElement;
  fireEvent.change(box, { target: { value: 'BIKE' } });
  fireEvent.keyDown(box, { key: 'Enter' });
  expect(screen.queryByText('Save lines')).toBeNull();
  answer({ results: [{ id: 3, ida: 'BIKE', name: 'Bike' }] });
  expect(await screen.findByText('Save lines')).toBeTruthy();
  expect(screen.getByText(/BIKE — Bike/)).toBeTruthy();
  expect(box.value).toBe('');
});

it('Enter never adds the match of an older search than the words in the box', async () => {
  const answers: Record<string, (value: unknown) => void> = {};
  api.searchItems.mockReset().mockImplementation((q: string) => new Promise((resolve) => { answers[q] = resolve; }));
  production();
  const box = await screen.findByPlaceholderText(/Add an item/) as HTMLInputElement;
  fireEvent.change(box, { target: { value: 'BI' } });
  await waitFor(() => expect(answers.BI).toBeTruthy());
  answers.BI({ results: [{ id: 4, ida: 'BIB', name: 'Bib' }] });
  await screen.findByText(/BIB — Bib/);
  fireEvent.change(box, { target: { value: 'BIKE' } });
  fireEvent.keyDown(box, { key: 'Enter' });          // BIB is still listed; it answers "BI", not "BIKE"
  expect(screen.queryByText('Save lines')).toBeNull();
  await waitFor(() => expect(answers.BIKE).toBeTruthy());
  answers.BIKE({ results: [{ id: 3, ida: 'BIKE', name: 'Bike' }] });
  expect(await screen.findByText('Save lines')).toBeTruthy();
  expect(screen.getByText(/BIKE — Bike/)).toBeTruthy();
  expect(screen.queryByText(/BIB — Bib/)).toBeNull();
});

it('Enter on words that match nothing says so, and adds nothing', async () => {
  api.searchItems.mockReset().mockResolvedValue({ results: [] });
  production();
  const box = await screen.findByPlaceholderText(/Add an item/) as HTMLInputElement;
  fireEvent.change(box, { target: { value: 'NOPE' } });
  fireEvent.keyDown(box, { key: 'Enter' });
  await waitFor(() => expect(said).toHaveBeenCalledWith(expect.objectContaining({ type: 'toast/showToast',
    payload: expect.objectContaining({ message: 'No item matches "NOPE", so nothing was added.', type: 'error' }) })));
  expect(screen.queryByText('Save lines')).toBeNull();
});
