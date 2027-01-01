// @vitest-environment jsdom
/** A record a form links shows on a tab whenever the form is opened. "+ link" gave a rep or a vendor a tab that lasted
 *  only until the page closed; reopened, the record showed on no tab and "+ link" no longer offered its kind (live walk
 *  2027-01-01, Action 38 and rep 5502). */
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

const api = vi.hoisted(() => ({ getRecord: vi.fn(), saveRecord: vi.fn(), getModelNames: vi.fn() }));
const dispatch = vi.hoisted(() => () => undefined);
vi.mock('@/api/wcapi', async (real) => ({ ...(await real() as object), ...api }));
vi.mock('react-redux', async (real) => ({ ...(await real() as object), useDispatch: () => dispatch,
  useSelector: (f: any) => { try { return f({ auth: { user: { id: 1, role: 'admin' } }, company: {} }); } catch { return undefined; } } }));
vi.mock('@/context/WindowManagerContext', () => { const w = { ensureWindow: vi.fn(), closeWindow: vi.fn() }; return { useWindowManager: () => w }; });
const MODELS = ['action', 'contact', 'customer', 'manufacturer', 'project', 'rep', 'vendor'];
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({ hasModelAccess: () => true, canViewField: () => true, canEditField: () => true,
  getModelPermissions: (m: string) => (MODELS.includes(m) ? {} : null) }) }));
vi.mock('@/hooks/useEditHold', () => ({ useEditHold: () => ({ heldBy: null, touch: () => {}, forget: () => {} }) }));
vi.mock('@/hooks/useAddRecord', () => ({ useAddRecord: () => vi.fn() }));
vi.mock('@/hooks/useModelBehaviors', () => ({ useModelBehaviors: () => ({}) }));
const LAYOUT = vi.hoisted(() => ({ layout: { model: 'action', family: 'org', sections: [{ type: 'header', columns: [] },
  { type: 'tabs', tabs: [{ label: 'contacts', content: 'contacts' }] }, { type: 'json_tree' }], edit_rules: {} }, loading: false, error: null, invalidate: () => {} }));
vi.mock('@/hooks/useDetailLayout', () => ({ useDetailLayout: () => LAYOUT }));
vi.mock('@/apps/transactions/components/detail/HeaderRenderer', () => ({ default: () => null }));
vi.mock('@/apps/transactions/components/detail/JsonSectionRenderer', () => ({ default: () => null }));
vi.mock('@/components/common/DetailToolbar', () => ({ default: () => null, DetailToolbar: () => null }));
vi.mock('@/apps/common/components/panels/LinkedRecordsPanel', () => ({ LinkedRecordsPanel: (p: any) => <p>list of {p.linkedModel}</p> }));
import { DbForm } from '../DbForm';

const open = async (links: Record<string, unknown>, own: Record<string, unknown> = {}) => {
  api.getRecord.mockResolvedValue({ record: { id: 38, version: 1, ...own, refs: { links } }, may_edit: true });
  render(<MemoryRouter><DbForm modelName="action" recordId={38} /></MemoryRouter>);
  await waitFor(() => expect(document.querySelector('[data-wc-tab]')).toBeTruthy());
};
const tabs = () => [...document.querySelectorAll('[data-wc-tab]')].map((t) => t.getAttribute('data-wc-tab'));
const offered = async () => {
  fireEvent.click(document.querySelector('[data-wc-tab="_link"]')!);
  await screen.findByRole('button', { name: 'vendor' });
  return MODELS.filter((m) => screen.queryAllByRole('button', { name: m }).some((b) => !b.hasAttribute('data-wc-tab')));
};
beforeEach(() => {
  api.getModelNames.mockReset().mockResolvedValue({ model_names: MODELS });
  api.saveRecord.mockReset().mockResolvedValue({});
});
afterEach(cleanup);

it('a reopened record has a tab for each kind it links, and that tab lists the records', async () => {
  await open({ rep: [{ id: 5502 }], contact: [{ id: 7 }], children: [{ id: 1 }], action_line: [{ id: 2 }] });
  expect(tabs()).toEqual(['contacts', 'rep', '_link']);
  fireEvent.click(document.querySelector('[data-wc-tab="rep"]')!);
  expect(await screen.findByText('list of rep')).toBeTruthy();
});

it('a record one of its own fields already names is not given a tab', async () => {
  await open({ project: [{ id: 5 }], vendor: [{ id: 9 }, { id: 10 }] }, { project_id: 5, vendor_id: 9 });
  expect(tabs()).toEqual(['contacts', 'vendor', '_link']);
});

it('"+ link" offers again a kind whose list is empty, opens its tab, and writes nothing over the record', async () => {
  await open({ rep: [{ id: 5502 }], vendor: [] });
  expect(await offered()).toEqual(['customer', 'manufacturer', 'project', 'vendor']);
  fireEvent.click(screen.getByRole('button', { name: 'vendor' }));
  expect(await screen.findByText('list of vendor')).toBeTruthy();
  expect(api.saveRecord).not.toHaveBeenCalled();
});

it('a kind not linked before is listed in refs.links and opened, as before', async () => {
  await open({});
  await offered();
  fireEvent.click(screen.getByRole('button', { name: 'vendor' }));
  await waitFor(() => expect(tabs()).toContain('vendor'));
  expect(api.saveRecord).toHaveBeenCalledWith('action', { id: 38, 'refs.links.vendor': [] });
});
