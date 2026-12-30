/** Workflow, Populate Commission on a quote, order and invoice (browser walk 2026-12-30, defect 22): two messages
 *  told a person to use it and no screen offered it. Accounting and an admin, as the server gates it as shipped. */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { Provider } from 'react-redux';
import { configureStore } from '@reduxjs/toolkit';
import { MemoryRouter } from 'react-router-dom';

const { post } = vi.hoisted(() => ({ post: vi.fn() }));
vi.mock('@/api/axios', () => ({ default: { post }, authClient: {} }));
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({ hasModelAccess: () => true }) }));

import WorkflowSelect from '../WorkflowSelect';

const toasts: { message: string; type: string }[] = [];
const offered = (modelName: string, role: string, record: Record<string, unknown> = { id: 7 }) => {
  const store = configureStore({
    reducer: {
      auth: () => ({ user: { role } }),
      toast: (state: unknown = null, action: { type: string; payload?: { message: string; type: string } }) => {
        if (action.type === 'toast/showToast' && action.payload) toasts.push(action.payload);
        return state;
      },
    },
  });
  render(<MemoryRouter><Provider store={store}><WorkflowSelect modelName={modelName} record={record} mayEdit /></Provider></MemoryRouter>);
  return Array.from(screen.getByRole('combobox').querySelectorAll('option')).map((option) => option.textContent);
};
afterEach(() => { cleanup(); vi.restoreAllMocks(); post.mockReset(); toasts.length = 0; });

describe('Workflow, Populate Commission', () => {
  it.each(['quote', 'order', 'invoice'])('is offered to accounting on a %s', (model) => {
    expect(offered(model, 'accounting')).toContain('Populate Commission');
  });
  it('is offered to an admin and not to sales, whom the server refuses as shipped', () => {
    expect(offered('invoice', 'admin')).toContain('Populate Commission');
    cleanup();
    expect(offered('invoice', 'sales')).not.toContain('Populate Commission');
  });
  it('is not offered on a journalized invoice, whose commission is posted', () => {
    expect(offered('invoice', 'accounting', { id: 7, dt_journaled: 1 })).not.toContain('Populate Commission');
  });
  it('is not offered on a purchase', () => {
    expect(offered('purchase', 'accounting')).not.toContain('Populate Commission');
  });
  it('posts the command on the record and says what the server set', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    post.mockResolvedValue({ data: { data: { result: { populated: true, messages: ['Commission on order 12-so: Prairie 10.00'] } } } });
    offered('order', 'accounting');
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'populate_commission' } });
    await waitFor(() => expect(post).toHaveBeenCalledWith('/wcapi/order/7/populate_commission/', {}));
    await waitFor(() => expect(toasts).toHaveLength(1));
    expect(toasts[0]).toEqual({ message: 'Commission populated. Commission on order 12-so: Prairie 10.00.', type: 'success' });
  });
  it('says so, as a warning, when nothing was set', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    post.mockResolvedValue({ data: { data: { result: { populated: false, messages: ['No commission was set: order 12-so names no rep.'] } } } });
    offered('order', 'accounting');
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'populate_commission' } });
    await waitFor(() => expect(toasts).toHaveLength(1));
    expect(toasts[0]).toEqual({ message: 'No commission was populated. No commission was set: order 12-so names no rep.', type: 'error' });
  });
});
