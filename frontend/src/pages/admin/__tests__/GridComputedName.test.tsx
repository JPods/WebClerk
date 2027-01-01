/** The staff field grid offers for typing only what a save takes. A party's display_name is worked out from its company:
 *  typed in, it was refused ("not a field of customer"), and the other edits with it (live test 2027-01-01).
 *  The page, the list's data and the grid are the real ones; the server is stood in for. */
import { afterEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

const h = vi.hoisted(() => ({ save: vi.fn<(...args: unknown[]) => Promise<object>>(async () => ({})), grid: {} as any }));
const state = vi.hoisted(() => ({ auth: { isAuthenticated: true, user: { id: 1, role: 'owner', is_staff: true, is_superuser: true } }, company: {} }));
const dispatch = vi.hoisted(() => () => undefined);
const FIELDS = ['company', 'display_name', 'customer_id', 'price_level', 'phone'];
const ROW = { id: 5, ida: 'C-5', version: 1, company: 'Acme', display_name: 'Acme', customer_id: 9, price_level: 'retail', phone: '4055551234', config: {} };
const DEFINITION = { id: 41, parent_model: 'customer', config: { layout: { list: { default: { columns: [{ field: 'company', width: 120 }] } }, detail: { default: { fields: ['company', 'display_name', 'customer_id', 'price_level', 'phone'] } } } } };
vi.mock('react-redux', async (real) => ({ ...(await real() as object), useDispatch: () => dispatch, useSelector: (f: any) => f(state) }));
vi.mock('@/store/hooks', () => ({ useAppSelector: (f: any) => f(state), useAppDispatch: () => dispatch }));
vi.mock('react-router-dom', () => import('react-router'));        // one router, as the browser has
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({ hasModelAccess: () => true }), useMayView: () => ({ mayView: () => true }) }));
vi.mock('@/hooks/useSchemaFormats', () => ({ useSchemaFormats: () => ({}) }));
vi.mock('@/hooks/useReportShortcuts', () => ({ useReportShortcuts: () => {} }));
vi.mock('@/utils/contactUI', async (real) => ({ ...(await real() as object), loadUIFromServer: async () => undefined, setUI: () => undefined }));
vi.mock('@/utils/formatting', async (real) => ({ ...(await real() as object), companyFormatting: async () => ({}) }));
vi.mock('@/components/common/DataGrid', () => ({ default: (p: any) => { h.grid = p; return null; } }));
vi.mock('@/components/common/WorkflowSelect', () => ({ callCommand: vi.fn(), isPublisherLogin: () => false, WorkflowSelect: () => null }));
vi.mock('@/components/common/ReportsDialog', () => ({ default: () => null }));
vi.mock('../TouchBar', () => ({ TouchBar: () => null, TOUCH_MODELS: new Set() }));
vi.mock('../MatchCandidatesPanel', () => ({ MatchCandidatesPanel: () => null }));
vi.mock('@/api/wcapi', async (real) => ({ ...(await real() as object),
  getModelNames: async () => ({ model_names: ['customer'] }),
  // As the server names them: the model's columns (a link by its own name), and the computed name it filters on one.
  getModelDetail: async () => ({ model: { fields: [{ name: 'id', type: 'BigAutoField' }, { name: 'company', type: 'CharField' }, { name: 'customer', type: 'ForeignKey' }, { name: 'price_level', type: 'CharField' }, { name: 'config', type: 'JSONField' }], filters_as: { display_name: 'company' } } }),
  getRecords: async (model: string, params: any) => (model === 'setting' ? { results: params.purpose === 'wc:model' ? [DEFINITION] : [] } : { results: [ROW], total: 1 }),
  getRecord: async () => ({ record: { ...ROW } }), manageAction: async () => ({}), saveRecord: (...a: unknown[]) => h.save(...a) }));
import DataBrowser from '../DataBrowser';

afterEach(() => { cleanup(); window.history.pushState({}, '', '/'); });

it('a computed name is shown and cannot be typed in; the model\'s own fields can, and are saved', async () => {
  window.history.pushState({}, '', '/db?model=customer&view=detail');
  const { container } = render(<MemoryRouter initialEntries={['/db?model=customer&view=detail']}><DataBrowser /></MemoryRouter>);
  await waitFor(() => expect(h.grid.onSelectRecord).toBeTruthy());
  act(() => h.grid.onSelectRecord(5));
  const box = (name: string) => container.querySelector<HTMLInputElement>(`.db-detail-pane [name="${name}"]`);
  await waitFor(() => expect(FIELDS.map((f) => !!box(f))).toEqual(FIELDS.map(() => true)));
  expect(box('display_name')!.value).toBe('Acme');
  expect(FIELDS.filter((f) => box(f)!.disabled)).toEqual(['display_name', 'phone']);
  expect(FIELDS.filter((f) => !h.grid.fieldEditable(f))).toEqual(['display_name', 'phone']);          // edit in list, the same
  fireEvent.change(box('price_level')!, { target: { value: 'wholesale' } });
  fireEvent.click(screen.getByTitle('Save'));
  await waitFor(() => expect(h.save).toHaveBeenCalledWith('customer', { id: 5, version: 1, price_level: 'wholesale' }));
});
