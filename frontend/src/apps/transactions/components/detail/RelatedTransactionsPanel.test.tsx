/** Related asks for the kinds of document the login's role views, and offers no tab on another: a
 *  rep's panel failed whole because it asked for work orders and payments (2026-12-26). */
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';

const { getRecords, getRecord, hidden } = vi.hoisted(() => ({ getRecords: vi.fn(), getRecord: vi.fn(), hidden: { models: [] as string[] } }));
vi.mock('@/api/wcapi', async (real) => ({ RecordNotFound: (await real<any>()).RecordNotFound, getRecords, getRecord }));
vi.mock('@/context/WindowManagerContext', () => ({ useWindowManager: () => ({ ensureWindow: vi.fn() }) }));
vi.mock('@/hooks/usePanelAdd', () => ({ usePanelOpen: () => ({ openWindow: vi.fn() }) }));
vi.mock('@/apps/common/components/CollapsiblePanel', () => ({ PanelFrame: ({ children, status }: any) => <div>{status.error || children}</div> }));
vi.mock('@/apps/common/components/panels/DbColumns', () => ({ DbColumns: ({ data }: any) => <ul>{data.map((r: any) => <li key={r.id}>{r.ida}</li>)}</ul> }));
const viewRefusal = (m: string) => (hidden.models.includes(m) ? `Your role does not view ${m} records.` : null);
const access = { loading: false, viewRefusal };
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => access }));
import { RecordNotFound } from '@/api/wcapi';
import RelatedTransactionsPanel from './RelatedTransactionsPanel';

const REP = ['purchase', 'workorder', 'receipt', 'cash'];
const asked = () => [...new Set(getRecords.mock.calls.map((c) => c[0]))].sort();
beforeEach(() => {
  hidden.models = REP;
  getRecord.mockReset().mockResolvedValue({ record: { id: 3, ida: 'Q-3' } });
  getRecords.mockReset().mockImplementation(async (model: string, p: any) => {
    if (hidden.models.includes(model)) throw Object.assign(new Error('400'), { response: { status: 400 } });
    return { results: model === 'invoice' && p.parent_model === 'order' ? [{ id: 9, ida: 'I-9' }] : [] };
  });
});
afterEach(cleanup);

it('a rep sees the related documents they read, and is asked nothing else', async () => {
  render(<RelatedTransactionsPanel modelName="order" record={{ id: 1, parent_model: 'quote', parent_id: 3 }} />);
  expect(await screen.findByText('Q-3')).toBeTruthy();
  expect(asked()).toEqual(['invoice', 'order', 'quote']);
  expect(screen.getAllByRole('button').map((b) => b.textContent)).toEqual(['Quote (1)', 'Invoice (1)']);
});

it('an employee is asked for every kind', async () => {
  hidden.models = [];
  render(<RelatedTransactionsPanel modelName="order" record={{ id: 1 }} />);
  expect(await screen.findByText('I-9')).toBeTruthy();
  expect(asked()).toEqual(['cash', 'invoice', 'order', 'purchase', 'quote', 'receipt', 'workorder']);
});

// The order of a void invoice was deleted: the panel said "order 157 was not found" and offered Try again (2027-01-01).
it('a source that was deleted, or that the login does not see, ends the chain; the rest is shown', async () => {
  getRecord.mockRejectedValue(new RecordNotFound('quote', 3));
  render(<RelatedTransactionsPanel modelName="order" record={{ id: 1, parent_model: 'quote', parent_id: 3 }} />);
  expect(await screen.findByText('I-9')).toBeTruthy();
});

it('a refusal says what the server said', async () => {
  getRecords.mockRejectedValue({ response: { status: 403, data: { message: 'Not for your role.' } }, message: 'Request failed' });
  render(<RelatedTransactionsPanel modelName="order" record={{ id: 1 }} />);
  expect(await screen.findByText('Not for your role.')).toBeTruthy();
});
