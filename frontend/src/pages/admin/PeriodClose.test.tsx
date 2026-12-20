import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { Provider } from 'react-redux';
import { configureStore } from '@reduxjs/toolkit';
import { MemoryRouter } from 'react-router-dom';

const manageAction = vi.fn();
vi.mock('@/api/wcapi', async (real) => ({ ...(await real() as object), manageAction: (...a: unknown[]) => manageAction(...a) }));
vi.mock('@/api/axios', () => ({ default: { get: vi.fn(() => Promise.reject({ response: { status: 400,
  data: { error: { available: ['GL Export — Generic CSV'] } } } })) } }));
import PeriodClose, { closeLabel, dayLabel, unappliedRows, type PeriodStatus } from './PeriodClose';

const side = { count: 1, total: -40, parties: [{ model: 'vendor', id: 3, name: 'Supplier', count: 1, total: -40,
  cash: [{ id: 7, ida: '1007-cash', dt_created: 1, method: 'check', amount: -50, available: -40 }] }] };
const none = { count: 0, total: 0, parties: [] };
const status = (more: object = {}): PeriodStatus => ({
  suggested: { end_date: '2026-12-13', usual_end: '2026-12-20', length: 'week', today: '2026-12-20' },
  period: { start_date: null, end_date: '2026-12-13', closes_again: null },
  gl: { balanced: true, total_debits: 10, total_credits: 10, difference: 0, out_of_balance: [] },
  summary: { total_sales: 1, invoice_count: 1, total_purchases: 0, purchase_count: 0, total_cash_entries: 0, cash_count: 0,
    refunds: { credit_memo: { count: 2, amount: -35 }, expense: { count: 1, amount: -50 } } },
  unapplied_cash: { receivables: none, payables: side }, not_journalized: { count: 0, documents: [] },
  warnings: ['Cash is not applied yet.'], closed_through: null, reopen_warning: '', may_close: true, closes: [], ...more,
});
const show = () => render(
  <Provider store={configureStore({ reducer: () => ({ auth: {} }) })}><MemoryRouter><PeriodClose /></MemoryRouter></Provider>);

describe('PeriodClose', () => {
  beforeEach(() => manageAction.mockReset());

  it('says a day as that day in any time zone, and lists cash under its party', () => {
    expect(dayLabel('2026-12-13')).toContain('13');
    expect(unappliedRows(side)).toMatchObject([{ id: 7, available: -40, party: expect.stringContaining('Supplier (1') }]);
    expect(closeLabel(status())).toBe('Close anyway');
    expect(closeLabel(status({ warnings: [] }))).toBe('Close');
  });

  it('warns, links the cash, and closes past the warnings shown', async () => {
    manageAction.mockResolvedValue(status());
    show();
    const button = await screen.findByRole('button', { name: 'Close anyway' });
    expect(screen.getByText('Cash is not applied yet.')).toBeTruthy();
    expect(screen.getByText('1007-cash').getAttribute('href')).toBe('/cash/7');
    fireEvent.click(button);
    await waitFor(() => expect(manageAction).toHaveBeenCalledWith('close_period', { end_date: '2026-12-13', proceed: true }));
    expect(await screen.findByRole('status')).toBeTruthy();
  });

  it('does not proceed past a warning nobody was shown', async () => {
    manageAction.mockImplementation((action: string) => (action === 'close_period'
      ? Promise.reject({ response: { status: 409, data: { message: 'Cash…', error: { code: 'confirm_close' } } } })
      : Promise.resolve(status({ warnings: [] }))));
    show();
    fireEvent.click(await screen.findByRole('button', { name: 'Close' }));
    await waitFor(() => expect(manageAction).toHaveBeenCalledWith('close_period', { end_date: '2026-12-13', proceed: false }));
    expect((await screen.findByRole('alert')).textContent).toContain('Something changed');
  });

  it('shows a GL out of balance and who may not close', async () => {
    manageAction.mockResolvedValue(status({ gl: { balanced: false, total_debits: 21, total_credits: 20, difference: 1,
      out_of_balance: [{ ida: 'SJ-1', source_model: 'invoice', source_id: 4, difference: 1 }] } }));
    const { unmount } = show();
    expect((await screen.findByRole('alert')).textContent).toContain('SJ-1');
    expect((screen.getByRole('button', { name: 'Close anyway' }) as HTMLButtonElement).disabled).toBe(true);
    unmount();
    manageAction.mockResolvedValue(status({ may_close: false }));
    show();
    expect((await screen.findByRole('button', { name: 'Close anyway' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('reopens the last close only with a reason, and past the warning shown', async () => {
    manageAction.mockResolvedValue(status({ closed_through: '2026-12-06', reopen_warning: 'This period was sent to accounting.' }));
    show();
    fireEvent.click(await screen.findByRole('button', { name: 'Reopen' }));
    expect(screen.getByText('This period was sent to accounting.')).toBeTruthy();
    const go = screen.getByRole('button', { name: 'Reopen anyway' }) as HTMLButtonElement;
    expect(go.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText(/Why reopen/), { target: { value: ' a bill came late ' } });
    fireEvent.click(go);
    await waitFor(() => expect(manageAction).toHaveBeenCalledWith('reopen_period', { reason: 'a bill came late', proceed: true }));
  });

  it('offers no reopening when nothing is closed or the person may not', async () => {
    manageAction.mockResolvedValue(status({ closed_through: '2026-12-06', may_close: false }));
    const { unmount } = show();
    await screen.findByRole('button', { name: 'Close anyway' });
    expect(screen.queryByRole('button', { name: 'Reopen' })).toBeNull();
    unmount();
    manageAction.mockResolvedValue(status());
    show();
    await screen.findByRole('button', { name: 'Close anyway' });
    expect(screen.queryByRole('button', { name: 'Reopen' })).toBeNull();
  });
});
