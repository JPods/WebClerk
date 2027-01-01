/** Save in the Kanban's or the Gantt's card window closes it only when the server took the change. Refused, the window
 *  closed all the same and the change was lost (live test 2027-01-01). */
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';

const WHY = 'You can only change action records assigned to you.';
const api = vi.hoisted(() => ({ getRecord: vi.fn(), getRecords: vi.fn(), saveRecord: vi.fn(), getModelNames: vi.fn() }));
const dispatch = vi.hoisted(() => vi.fn());
vi.mock('@/api/wcapi', async (real) => ({ ...(await real() as object), ...api }));
vi.mock('@/store/hooks', () => ({ useAppSelector: (f: any) => f({ auth: { user: { id: 9, is_portal: true } }, company: {} }) }));
vi.mock('react-redux', async (real) => ({ ...(await real() as object), useDispatch: () => dispatch }));
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({ hasModelAccess: () => false }) }));
vi.mock('@/apps/common/components/panels/ContactPanel', () => ({ ContactPanel: () => null, normalizeRefsLinksContact: () => [] }));
vi.mock('@/components/common/panelRegistry', () => ({ renderPanel: () => null }));
vi.mock('@/components/common/DetailToolbar', () => ({ DetailToolbar: (p: any) => <button onClick={p.onSave}>Save</button> }));
import { ActionFloatingWindow } from './ActionFloatingWindow';

const onClose = vi.fn();
const onSaved = vi.fn();
const percent = () => screen.getByText('%_complete').parentElement!.querySelector('select')!;
const typeAndSave = async (autoSave: boolean) => {
  render(<MemoryRouter><ActionFloatingWindow actionId="41" autoSave={autoSave} onClose={onClose} onSaved={onSaved} /></MemoryRouter>);
  await waitFor(() => expect(percent()).toBeTruthy());
  fireEvent.change(percent(), { target: { value: '20' } });
  await act(async () => { fireEvent.click(screen.getByText('Save')); });
  await waitFor(() => expect(api.saveRecord).toHaveBeenCalledTimes(1));
  await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
};
beforeEach(() => {
  onClose.mockReset(); onSaved.mockReset(); dispatch.mockReset();
  api.getRecord.mockReset().mockResolvedValue({ record: { id: 41, percent_complete: 0, refs: { links: {} } } });
  api.getRecords.mockReset().mockResolvedValue({ results: [] });
  api.getModelNames.mockReset().mockResolvedValue({ model_names: [] });
  api.saveRecord.mockReset();
});
afterEach(cleanup);

it.each([['Kanban', true], ['Gantt', false]])('%s: refused, the window stays with the change and the reason', async (_page, autoSave) => {
  api.saveRecord.mockRejectedValue(new Error(WHY));
  await typeAndSave(autoSave);
  expect(onClose).not.toHaveBeenCalled();
  expect(percent().value).toBe('20');
  expect(screen.getByText(`not saved: ${WHY}`)).toBeTruthy();
});

it('taken, the window closes and the board is told once', async () => {
  api.saveRecord.mockResolvedValue({ record: { id: 41 }, messages: [] });
  await typeAndSave(true);
  expect(onClose).toHaveBeenCalledTimes(1);
  expect(onSaved).toHaveBeenCalledTimes(1);
});
