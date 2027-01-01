/** Edits an Undo puts back on the form beside a list are handed over once. They returned each time the record was opened,
 *  after a save too, and the next save was then refused as "modified by another user" (live test 2027-01-01).
 *  The form here is the real one (DbForm); the list's own data and the grid are stood in for. */
import { useState } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

const h = vi.hoisted(() => ({ dispatch: vi.fn(), stored: {} as any, sent: [] as any[], open: (() => undefined) as (id: number | null) => void, grid: {} as any }));
const state = vi.hoisted(() => ({ auth: { isAuthenticated: true, user: { id: 1, role: 'admin', roles: ['admin'] } }, company: {}, loading: {} }));
vi.mock('react-redux', async (real) => ({ ...(await real() as object), useDispatch: () => h.dispatch, useSelector: (f: any) => f(state) }));
vi.mock('react-router-dom', () => import('react-router'));        // one router, as the browser has
vi.mock('@/store/hooks', () => ({ useAppSelector: (f: any) => f(state), useAppDispatch: () => h.dispatch }));
const manager = vi.hoisted(() => ({ ensureWindow: () => undefined, closeWindow: () => undefined, updateWindowPath: () => undefined, beforeClose: () => () => undefined }));
vi.mock('@/context/WindowManagerContext', async (real) => ({ ...(await real() as object), useWindowManager: () => manager, useWindowManagerSafe: () => manager }));
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({ hasModelAccess: () => true, canViewField: () => true, canEditField: () => true, getModelPermissions: () => null }) }));
vi.mock('@/hooks/useEditHold', () => ({ useEditHold: () => ({ heldBy: null, touch: () => {}, forget: () => {} }) }));
vi.mock('@/hooks/useModelBehaviors', () => ({ useModelBehaviors: () => ({}) }));
vi.mock('@/hooks/useReportShortcuts', () => ({ useReportShortcuts: () => {} }));
const LAYOUT = vi.hoisted(() => ({ layout: { model: 'action', family: 'core', sections: [{ type: 'header', columns: [] }], edit_rules: {} }, loading: false, error: null, invalidate: () => {} }));
vi.mock('@/hooks/useDetailLayout', () => ({ useDetailLayout: () => LAYOUT }));
vi.mock('@/apps/transactions/components/detail/HeaderRenderer', () => ({ default: ({ onChange, data }: any) => <input aria-label="name" value={data.name} onChange={(e) => onChange('name', e.target.value)} /> }));
vi.mock('@/components/common/DetailToolbar', () => ({ default: () => null, DetailToolbar: () => null }));
vi.mock('@/components/common/DataGrid', () => ({ default: (p: any) => { h.grid = p; return null; } }));
vi.mock('@/components/common/WorkflowSelect', () => ({ callCommand: vi.fn(), isPublisherLogin: () => false, WorkflowSelect: () => null }));
vi.mock('@/components/common/ReportsDialog', () => ({ default: () => null }));
vi.mock('../TouchBar', () => ({ TouchBar: () => null, TOUCH_MODELS: new Set() }));
vi.mock('../MatchCandidatesPanel', () => ({ MatchCandidatesPanel: () => null }));
// The server: a save on an older version is refused, as its version check does.
vi.mock('@/api/wcapi', async (real) => ({ ...(await real() as object), getRecords: async () => ({ results: [] }),
  getRecord: async (_m: string, id: number) => ({ record: { ...h.stored[id] }, may_edit: true }),
  saveRecord: async (_m: string, body: any) => {
    h.sent.push(body);
    if (body.version !== h.stored[body.id].version) throw new Error('Record was modified by another user.');
    h.stored[body.id] = { ...h.stored[body.id], ...body, version: body.version + 1 };
    return {};
  } }));
vi.mock('@/hooks/useDataBrowser', async (real) => ({ ...(await real() as object), useDataBrowser: () => {
  const [id, setId] = useState<number | null>(7);
  h.open = setId;
  return { ...LIST, selectedId: id, selectedRecord: id ? { id, ida: `A-${id}` } : null, setSelectedId: setId };
} }));
const LIST = vi.hoisted(() => {
  const nothing = () => undefined;
  return { selectedModel: 'action', modelLabel: 'action', modelNames: ['action'], records: [{ id: 7 }, { id: 8 }], displayRecords: [{ id: 7 }, { id: 8 }], selectedRowIds: new Set(),
    savedViews: [], listFieldSpecs: [], detailFieldSpecs: [], visibleListFields: [], visibleDetailFields: [], allFields: [], fieldBehaviors: {}, fieldGroups: [], specWidths: {}, colWidths: {},
    totalRecords: 2, totalPages: 1, page: 0, subsetMode: 'all', searchTerm: '', fetchRecords: nothing, setIsDirty: nothing, setSelectedRecord: nothing, setSelectedRowIds: nothing, discardRecordEdits: nothing };
});
import DataBrowser from '../DataBrowser';
import { runToastAction } from '@/utils/toastActions';

const field = async () => (await screen.findAllByLabelText('name'))[0] as HTMLInputElement;          // the form draws two header cards
const reads = (text: string) => waitFor(async () => expect((await field()).value).toBe(text));
const type = async (text: string) => { fireEvent.change(await field(), { target: { value: text } }); await reads(text); };
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 30)); });
const press = async (title: string) => { fireEvent.click(screen.getByTitle(title)); await settle(); };
const undo = () => act(() => runToastAction(h.dispatch.mock.calls.map(([a]) => a?.payload).filter((p) => p?.action).slice(-1)[0].action.id));
const openAgain = async (id = 7) => { act(() => h.open(null)); await settle(); act(() => h.open(id)); await settle(); };
beforeEach(async () => {
  h.dispatch.mockReset(); h.sent.length = 0;
  h.stored = { 7: { id: 7, ida: 'A-7', version: 1, name: 'stored' }, 8: { id: 8, ida: 'A-8', version: 1, name: 'eight' } };
  render(<MemoryRouter><DataBrowser /></MemoryRouter>);
  await reads('stored');
});
afterEach(cleanup);

it('after Undo and Cancel the record opens as it is stored', async () => {
  await type('typed');
  await press('Discard Changes');
  await reads('stored');
  undo();
  await reads('typed');
  await openAgain();
  await reads('stored');
});

it('after Undo and Save the record opens as it was saved, and the next save is taken', async () => {
  await type('typed');
  await press('Discard Changes');
  undo();
  await reads('typed');
  await press('Save');
  expect(h.stored[7]).toMatchObject({ name: 'typed', version: 2 });
  await type('typed two');
  await press('Save');
  await openAgain();
  await reads('typed two');
  await type('typed three');
  await press('Save');
  expect(h.sent.map((b) => [b.version, b.name])).toEqual([[1, 'typed'], [2, 'typed two'], [3, 'typed three']]);
  expect(h.stored[7]).toMatchObject({ name: 'typed three', version: 4 });
});

it('the Undo of edits dropped by moving to another row is also used once', async () => {
  await type('typed');
  act(() => h.grid.onSelectRows(new Set([8]), 8));
  await reads('eight');
  fireEvent.click(screen.getByText('Undo'));
  await reads('typed');
  await openAgain();
  await reads('stored');
});
