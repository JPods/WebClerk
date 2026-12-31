/** A record's panels ask for what the login's role views; for the rest they say so, or offer nothing,
 *  and send no request the server must refuse (2026-12-26). */
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';

const { getRecords, getRecord, hidden } = vi.hoisted(() => ({ getRecords: vi.fn(), getRecord: vi.fn(), hidden: { models: [] as string[] } }));
vi.mock('react-redux', () => ({ useDispatch: () => vi.fn() }));
vi.mock('@/api/wcapi', () => ({ getRecords, getRecord, saveRecord: vi.fn(), createRecord: vi.fn() }));
vi.mock('@/context/WindowManagerContext', () => ({ useWindowManager: () => ({ ensureWindow: vi.fn() }) }));
vi.mock('@/hooks/usePanelAdd', () => ({ usePanelAdd: () => ({}), usePanelOpen: () => ({}) }));
vi.mock('./usePermissions', () => ({ usePermissions: () => ({ canView: true }) }));
vi.mock('./DbColumns', () => ({ DbColumns: ({ error, data, emptyMessage }: any) => <p>{error || (data.length ? `${data.length} rows` : emptyMessage)}</p> }));
const viewRefusal = (m: string) => (hidden.models.includes(m) ? `Your role does not view ${m} records.` : null);
const viewLimit = (m: string) => (m === 'document' ? 'Your role sees only checklist document records.' : null);
const access = { loading: false, viewRefusal, viewLimit, getModelPermissions: () => null, hasModelAccess: () => true };
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => access }));
import { LinkedRecordsPanel } from './LinkedRecordsPanel';
import TransactionsPanel from './TransactionsPanel';

const asked = () => [...new Set(getRecords.mock.calls.map((c) => c[0]))].filter((m) => m !== 'setting').sort();
beforeEach(() => { hidden.models = []; getRecords.mockReset().mockResolvedValue({ results: [] }); });
afterEach(cleanup);
const xref = () => render(<LinkedRecordsPanel linkedModel="item_xref" parentModel="item" parentId={5} byField="item_id" />);

it('a linked panel on a model the role does not view says so and does not ask', async () => {
  hidden.models = ['item_xref'];
  xref();
  expect(await screen.findByText('Your role does not view item_xref records.')).toBeTruthy();
  expect(asked()).toEqual([]);
});
it('one the role views is read', async () => {
  xref();
  await waitFor(() => expect(asked()).toEqual(['item_xref']));
});
it('an empty list of a model the role reads in part says so, and any other says none are linked', async () => {
  getRecord.mockResolvedValue({ record: { refs: { links: { document: [{ id: 9 }] } } } });
  render(<LinkedRecordsPanel linkedModel="document" parentModel="order" parentId={5} />);
  expect(await screen.findByText('Your role sees only checklist document records.')).toBeTruthy();
  expect(asked()).toEqual(['document']);
  cleanup();
  xref();
  expect(await screen.findByText(/^No .* linked$/)).toBeTruthy();
});
it("a customer's transactions are the kinds the role views", async () => {
  hidden.models = ['cash', 'ledger'];
  render(<TransactionsPanel orgType="customer" orgId={3} />);
  await waitFor(() => expect(asked()).toEqual(['invoice', 'order', 'quote']));
  expect(screen.queryByText(/Cash/)).toBeNull();
});
