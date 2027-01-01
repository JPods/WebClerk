// @vitest-environment jsdom
// What is typed and not saved is saved before any Workflow command runs, and the command does not run when that save is
// refused. To Invoice and To Receipt made the document from the stored figures, without a word (live test 2027-01-01):
// each entry had to ask for the save, and twenty-odd did not.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { Provider } from 'react-redux';
import { configureStore } from '@reduxjs/toolkit';
import { MemoryRouter } from 'react-router-dom';

const order = vi.hoisted(() => [] as string[]);
const post = vi.hoisted(() => vi.fn());
vi.mock('@/api/axios', () => ({ default: { post }, authClient: {} }));
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({ hasModelAccess: () => true }) }));
vi.mock('react-router-dom', async (real) => ({ ...(await real() as object), useNavigate: () => (to: string) => order.push(`open ${to}`) }));
vi.mock('../SerialIssueDialog', () => ({ default: () => <p>dialog</p> }));
vi.mock('../ProductionNoteDialog', () => ({ default: () => <p>dialog</p> }));
vi.mock('../InvoiceTimeDialog', () => ({ default: () => <p>dialog</p> }));
vi.mock('../ConnectionKeysDialog', () => ({ default: () => <p>dialog</p> }));
vi.mock('../LedgerDialogs', () => Object.fromEntries(['JournalEntryDialog', 'RefundDialog', 'ReverseEntryDialog', 'SettleChargeDialog', 'SettleRefundDialog', 'UnapplyDialog']
  .map((name) => [name, () => <p>dialog</p>])));
import WorkflowSelect, { ACTION_CONFIGS } from '../WorkflowSelect';

// A record on which each entry is offered: an entry has its own condition, so each is asked with what meets it.
const MEETS = [{}, { dt_journaled: 1 }, { status: 'locked' }, { status: 'refund-unknown' }, { status: 'processing' }, { status: 'proposed', category: 'correction' },
  { status: 'complete', gateway_transaction_id: 'g' }, { parent_model: 'order', parent_id: 3 }, { source_model: 'manual' }, { label: { state: 'bought' } },
  { email: 'a@b.example', customer: 1, vendor: 1, manufacturer: 1, rep: 1 }, { security_level: 0 },
  { purpose: 'warranty-claim', refs: { links: { serial: [{ id: 4 }] } } }].map((r) => ({ id: 7, ...r }));
const USER = { role: 'admin', is_superuser: true };
const ENTRIES = Object.entries(ACTION_CONFIGS).flatMap(([model, entries]) => entries.map((entry) => [model, entry.key] as const));

const choose = (model: string, key: string, onSaveFirst: () => Promise<boolean>) => {
  const entry = ACTION_CONFIGS[model].find((a) => a.key === key)!;
  const record = MEETS.find((r) => (!entry.when || entry.when(r, USER as any)) && (!entry.on || entry.on(r)));
  if (!record) throw new Error(`no record offers ${model} ${key}`);
  const store = configureStore({ reducer: { auth: () => ({ user: USER }), toast: (s: unknown = null) => s } });
  render(<MemoryRouter><Provider store={store}><WorkflowSelect modelName={model} record={record} mayEdit onSaveFirst={onSaveFirst} /></Provider></MemoryRouter>);
  fireEvent.change(screen.getByRole('combobox'), { target: { value: key } });
};
beforeEach(() => {
  order.length = 0;
  post.mockReset().mockImplementation(async () => { order.push('command'); return { data: { data: { result: {} } } }; });
  vi.spyOn(window, 'confirm').mockReturnValue(true);
  vi.spyOn(window, 'prompt').mockReturnValue('5');
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe('every Workflow entry', () => {
  it.each(ENTRIES)('%s %s: saves what is typed, then acts', async (model, key) => {
    choose(model, key, async () => { order.push('save'); return true; });
    await waitFor(() => expect(order.length > 1 || screen.queryByText('dialog')).toBeTruthy());
    expect(order[0]).toBe('save');
  });

  it.each(ENTRIES)('%s %s: does nothing when the save is refused', async (model, key) => {
    const refused = vi.fn(async () => false);
    choose(model, key, refused);
    await waitFor(() => expect(refused).toHaveBeenCalledTimes(1));
    await new Promise((r) => setTimeout(r, 0));
    expect(order).toEqual([]);
    expect(screen.queryByText('dialog')).toBeNull();
  });
});

it('a question answered no saves nothing', async () => {
  vi.mocked(window.confirm).mockReturnValue(false);
  const save = vi.fn(async () => true);
  choose('order', 'to_invoice', save);
  await new Promise((r) => setTimeout(r, 0));
  expect(save).not.toHaveBeenCalled();
  expect(order).toEqual([]);
});
