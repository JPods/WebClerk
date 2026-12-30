// @vitest-environment jsdom
// A journalized invoice answered "Record was modified by another user" to the next Save on the same form (browser
// pass m21, defect 6): Journalize changed the record and the form kept the copy, and the version, it had before.
// Journalize now reads the record again, as Unjournalize, Lock and every other command that rewrites it does.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { Provider } from 'react-redux';
import { configureStore } from '@reduxjs/toolkit';
import { MemoryRouter } from 'react-router-dom';

const { post } = vi.hoisted(() => ({ post: vi.fn() }));
vi.mock('@/api/axios', () => ({ default: { post }, authClient: {} }));
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({ hasModelAccess: () => true }) }));

import WorkflowSelect, { ACTION_CONFIGS } from '../WorkflowSelect';

afterEach(() => { cleanup(); vi.restoreAllMocks(); post.mockReset(); });

describe('Journalize', () => {
  it('reloads the record on every document that has it', () => {
    const journalized = Object.entries(ACTION_CONFIGS).filter(([, actions]) => actions.some((a) => a.command === 'journalize'));
    expect(journalized.map(([model]) => model).sort()).toEqual(['cash', 'invoice', 'receipt', 'workorder']);
    for (const [, actions] of journalized) expect(actions.find((a) => a.command === 'journalize')?.reload).toBe(true);
  });

  it('reads the invoice again once the server has posted it, so the form holds its new version', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    post.mockResolvedValue({ data: { data: { result: { created: 2, postings: [] } } } });
    const onRefresh = vi.fn();
    const store = configureStore({ reducer: { auth: () => ({ user: { role: 'accounting' } }), toast: (s: unknown = null) => s } });
    render(<MemoryRouter><Provider store={store}>
      <WorkflowSelect modelName="invoice" record={{ id: 7, status: 'released', version: 10 }} mayEdit onRefresh={onRefresh} />
    </Provider></MemoryRouter>);
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'journalize' } });
    await waitFor(() => expect(post).toHaveBeenCalledWith('/wcapi/invoice/7/journalize/', {}));
    await waitFor(() => expect(onRefresh).toHaveBeenCalled());
  });
});
