/** Workflow, Credit Memo on an invoice (Bill, 2026-12-30, Q897: "yes on the invoice. Credit memos should not be
 *  cloned."): offered on an invoice, not on a credit memo, and Clone is not offered on a credit memo either. */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { Provider } from 'react-redux';
import { configureStore } from '@reduxjs/toolkit';
import { MemoryRouter } from 'react-router-dom';

const { post } = vi.hoisted(() => ({ post: vi.fn() }));
vi.mock('@/api/axios', () => ({ default: { post }, authClient: {} }));
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({ hasModelAccess: () => true }) }));

import WorkflowSelect, { isCreditMemo } from '../WorkflowSelect';

const offered = (record: Record<string, unknown>) => {
  const store = configureStore({ reducer: { auth: () => ({ user: { role: 'sales' } }) } });
  render(<MemoryRouter><Provider store={store}><WorkflowSelect modelName="invoice" record={record} mayEdit /></Provider></MemoryRouter>);
  return Array.from(screen.getByRole('combobox').querySelectorAll('option')).map((option) => option.textContent);
};
afterEach(() => { cleanup(); vi.restoreAllMocks(); post.mockReset(); });

describe('Workflow, Credit Memo on an invoice', () => {
  it('is offered on an invoice, with Clone', () => {
    const options = offered({ id: 7, totals: { total: 70.78 } });
    expect(options).toContain('Credit Memo');
    expect(options).toContain('Clone');
  });
  it('is not offered on a credit memo, and neither is Clone', () => {
    const options = offered({ id: 8, totals: { total: -70.78 } });
    expect(options).not.toContain('Credit Memo');
    expect(options).not.toContain('Clone');
  });
  it('knows a credit memo by its total', () => {
    expect([isCreditMemo({ totals: { total: -1 } }), isCreditMemo({ totals: { total: 0 } }), isCreditMemo({}), isCreditMemo(null)])
      .toEqual([true, false, false, false]);
  });
  it('says what the memo keeps before it posts the command', async () => {
    const asked = vi.spyOn(window, 'confirm').mockReturnValue(true);
    post.mockResolvedValue({ data: { data: { result: { invoice_id: 9, invoice_ida: '1009-inv', messages: [] } } } });
    offered({ id: 7, totals: { total: 70.78 } });
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'credit_memo' } });
    await waitFor(() => expect(post).toHaveBeenCalledWith('/wcapi/invoice/7/credit_memo/', {}));
    expect(String(asked.mock.calls[0][0])).toContain('at the prices and discounts this invoice charged');
  });
});
