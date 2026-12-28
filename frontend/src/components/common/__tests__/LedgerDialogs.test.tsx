// @vitest-environment jsdom
// Unapply, Settle refund, Journal entry and Reverse entry in the workflow list: for accounting and admin, with what
// the command needs typed first, and the server's sentence shown when it refuses (Bill, 2026-12-28, Q787-Q789).
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { Provider } from 'react-redux';
import { configureStore } from '@reduxjs/toolkit';
import { MemoryRouter } from 'react-router-dom';

const { post } = vi.hoisted(() => ({ post: vi.fn() }));
vi.mock('@/api/axios', () => ({ default: { post }, authClient: {} }));
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({ hasModelAccess: () => false }) }));

import WorkflowSelect from '../WorkflowSelect';

const answers = (result: unknown) => ({ data: { data: { result } } });
const show = (modelName: string, record: object, role = 'accounting') => {
  render(<MemoryRouter><Provider store={configureStore({ reducer: { auth: () => ({ user: { role } }) } })}>
    <WorkflowSelect modelName={modelName} record={{ id: 7, ...record }} /></Provider></MemoryRouter>);
  return screen.queryAllByRole('option').map((o) => (o as HTMLOptionElement).value);
};
const choose = (value: string) => fireEvent.change(screen.getByTitle('Workflow: act on this record'), { target: { value } });
afterEach(() => { cleanup(); post.mockReset(); });

describe('the ledger commands of the workflow list', () => {
  it('are offered to accounting and admin, where they apply', () => {
    for (const role of ['accounting', 'admin']) {
      expect(show('cash', { status: 'complete' }, role)).toContain('unapply'); cleanup();
      expect(show('invoice', {}, role)).toContain('unapply'); cleanup();
    }
    expect(show('cash', { status: 'refund-unknown' })).toContain('settle_refund'); cleanup();
    expect(show('cash', { status: 'complete' })).not.toContain('settle_refund'); cleanup();
    for (const status of ['charge-unknown', 'processing']) { expect(show('cash', { status })).toContain('settle_charge'); cleanup(); }
    expect(show('cash', { status: 'complete' })).not.toContain('settle_charge'); cleanup();
    expect(show('cash', { status: 'charge-unknown' }, 'sales')).not.toContain('settle_charge'); cleanup();
    expect(show('gl_journal', { source_model: 'manual' })).toContain('reverse_entry'); cleanup();
    expect(show('gl_journal', { source_model: 'invoice' })).toEqual([]); cleanup();
    expect(show('gl_account', {}, 'sales')).toEqual([]); cleanup();
    expect(show('invoice', {}, 'sales')).not.toContain('unapply');
  });

  it('unapply asks which application and a reason, and shows a refusal without closing', async () => {
    post.mockResolvedValueOnce(answers({ applications: [{ application: 3, cash_id: 7, invoice_id: 9, amount: 60 }] }));
    show('cash', {});
    choose('unapply');
    const reason = await screen.findByLabelText('reason *');
    const button = screen.getByRole('button', { name: 'Unapply' }) as HTMLButtonElement;
    expect(screen.getByText('$60.00 · invoice 9')).toBeTruthy();
    expect(button.disabled).toBe(true);
    fireEvent.change(reason, { target: { value: 'wrong invoice' } });
    post.mockRejectedValueOnce({ response: { status: 409, data: { message: 'Nothing was unapplied: zz', error: { code: 'not_unapplied' } } } });
    fireEvent.click(button);
    expect(await screen.findByText(/Nothing was unapplied: zz/)).toBeTruthy();
    post.mockResolvedValueOnce(answers({ state: 'reversed' }));
    fireEvent.click(button);
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(post).toHaveBeenLastCalledWith('/wcapi/cash/7/unapply/', { application: 3, reason: 'wrong invoice' });
  });

  it('a journal entry sends its memo and the lines that were typed', async () => {
    post.mockResolvedValue(answers({ entry: 'MJ-4' }));
    show('gl_account', { ida: '1000-bank' });
    choose('journal_entry');
    expect((await screen.findByRole('button', { name: 'Post' }) as HTMLButtonElement).disabled).toBe(true);
    const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
    type('memo *', 'accrual'); type('debit 1', '5'); type('account 2', '2000'); type('credit 2', '5');
    fireEvent.click(screen.getByText('Add line'));
    fireEvent.click(screen.getByRole('button', { name: 'Post' }));
    await waitFor(() => expect(post).toHaveBeenCalledWith('/wcapi/gl_account/7/journal_entry/', {
      memo: 'accrual', lines: [{ account: '1000-bank', debit: '5' }, { account: '2000', credit: '5' }] }));
  });

  it('settling a refund sends the outcome the person chose', async () => {
    post.mockResolvedValue(answers({ message: 'ok' }));
    show('cash', { status: 'refund-unknown' });
    choose('settle_refund');
    fireEvent.change(await screen.findByLabelText('outcome *'), { target: { value: 'not-refunded' } });
    fireEvent.click(screen.getByRole('button', { name: 'Record' }));
    await waitFor(() => expect(post).toHaveBeenCalledWith('/wcapi/cash/7/settle_refund/', { outcome: 'not-refunded', reference: '' }));
  });

  it('settling a charge sends the outcome and the processor reference', async () => {
    post.mockResolvedValue(answers({ message: 'ok' }));
    show('cash', { status: 'charge-unknown' });
    choose('settle_charge');
    fireEvent.change(await screen.findByLabelText('outcome *'), { target: { value: 'charged' } });
    fireEvent.change(screen.getByLabelText('reference'), { target: { value: 'txn-9' } });
    fireEvent.click(screen.getByRole('button', { name: 'Record' }));
    await waitFor(() => expect(post).toHaveBeenCalledWith('/wcapi/cash/7/settle_charge/', { outcome: 'charged', reference: 'txn-9' }));
  });

  const card = { status: 'complete', gateway_transaction_id: 'txn-1' };
  const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
  const button = () => screen.getByRole('button', { name: 'Refund' }) as HTMLButtonElement;

  it('a refund is offered for a completed card payment only', () => {
    for (const status of ['complete', 'partially-refunded']) { expect(show('cash', { ...card, status })).toContain('refund'); cleanup(); }
    for (const record of [{ status: 'complete' }, { ...card, status: 'refunded' }, { ...card, status: 'refund-unknown' }]) {
      expect(show('cash', record)).not.toContain('refund'); cleanup();
    }
    for (const role of ['sales', 'warehouse', 'production', 'support', 'rep', 'agent']) {
      expect(show('cash', card, role)).not.toContain('refund'); cleanup();
    }
    expect(show('cash', card, 'admin')).toContain('refund');
  });

  it('a part refund of a surcharged payment shows both parts as the server gives them, to be changed', async () => {
    post.mockResolvedValueOnce(answers({ left: 103.5, refund: 103.5, money: 100, surcharge: 3.5, choose: false }));
    show('cash', card);
    choose('refund');
    expect(await screen.findByText(/\$103\.50 is left to refund/)).toBeTruthy();
    expect(screen.queryByLabelText('surcharge')).toBeNull();                        // all of it: nothing to choose
    post.mockResolvedValueOnce(answers({ left: 103.5, refund: 50, money: 48.31, surcharge: 1.69, choose: true }));
    type('amount', '50');
    expect(button().disabled).toBe(true);                                           // its parts are not read yet
    fireEvent.blur(screen.getByLabelText('amount'));
    expect((await screen.findByLabelText('surcharge') as HTMLInputElement).value).toBe('1.69');
    expect(post).toHaveBeenLastCalledWith('/wcapi/cash/7/refund_preview/', { amount_cents: 5000 });
    type("customer's money", '50'); type('surcharge', '1');
    post.mockRejectedValueOnce({ response: { status: 400, data: { message: 'Change one of them zz', error: { code: 'refund_split' } } } });
    fireEvent.click(button());
    expect(await screen.findByText(/Change one of them zz/)).toBeTruthy();
    type('surcharge', '0');
    post.mockResolvedValueOnce(answers({ refund_cents: 5000, message: '' }));
    fireEvent.click(button());
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(post).toHaveBeenLastCalledWith('/wcapi/cash/7/refund/', { amount_cents: 5000, money_cents: 5000, surcharge_cents: 0 });
  });

  it('journalizing a payment is offered to accounting and admin', () => {
    for (const role of ['accounting', 'admin']) { expect(show('cash', card, role)).toContain('journalize'); cleanup(); }
    for (const role of ['sales', 'support', 'production', 'warehouse']) { expect(show('cash', card, role)).toEqual([]); cleanup(); }
  });

  it('a payment with no surcharge sends the amount alone', async () => {
    post.mockResolvedValueOnce(answers({ left: 100, refund: 100, money: 100, surcharge: 0, choose: false }));
    show('cash', card);
    choose('refund');
    await screen.findByText(/\$100\.00 is left/);
    post.mockResolvedValueOnce(answers({ refund_cents: 10000, message: '' }));
    fireEvent.click(button());
    await waitFor(() => expect(post).toHaveBeenLastCalledWith('/wcapi/cash/7/refund/', { amount_cents: 10000 }));
  });
});
