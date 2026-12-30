// @vitest-environment jsdom
// What the workflow list offers on a quote or order is what the server would take from this login: a rep works the
// document as sales does and makes no invoice (Bill, 2026-12-26, Q742), and changes none that has one (Q743).
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { Provider } from 'react-redux';
import { configureStore } from '@reduxjs/toolkit';
import { MemoryRouter } from 'react-router-dom';

const { post, role } = vi.hoisted(() => ({ post: vi.fn(), role: { rights: [] as string[] } }));
vi.mock('@/api/axios', () => ({ default: { post }, authClient: {} }));
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({
  hasModelAccess: (model: string, right: string) => role.rights.includes(`${model} ${right}`) }) }));

import WorkflowSelect from '../WorkflowSelect';

const REP = ['quote create', 'quote edit', 'order create', 'order edit'];
const SALES = [...REP, 'invoice create', 'purchase create', 'workorder create', 'time_entry edit'];
const offered = (modelName: string, rights: string[], mayEdit?: boolean) => {
  role.rights = rights;
  render(<MemoryRouter><Provider store={configureStore({ reducer: { auth: () => ({ user: { role: 'any' } }) } })}>
    <WorkflowSelect modelName={modelName} record={{ id: 7 }} mayEdit={mayEdit} /></Provider></MemoryRouter>);
  return screen.queryAllByRole('option').map((o) => (o as HTMLOptionElement).value).filter(Boolean);
};
afterEach(cleanup);

describe('the workflow list by role', () => {
  it('offers sales all of it', () => {
    expect(offered('order', SALES, true)).toEqual(
      ['to_invoice', 'pack', 'add_time', 'to_purchase', 'spawn_workorder', 'complete_order', 'clone_record', 'lock']);
  });
  it('offers a rep what takes the order, and no invoice, packing, purchase, work order or hours', () => {
    // Lock is whoever may change the document's (document_lock.py: the command's ordinary gate).
    expect(offered('order', REP, true)).toEqual(['complete_order', 'clone_record', 'lock']);
    cleanup();
    expect(offered('quote', REP, true)).toEqual(['to_order', 'clone_record', 'lock']);
  });
  it('offers nothing on a document this person may not change', () => {
    expect(offered('order', REP, false)).toEqual([]);
  });
  it('offers what the role may do while the server has not said', () => {
    expect(offered('order', REP)).toEqual(['complete_order', 'clone_record', 'lock']);
  });
  it('clones by the command on the document, which a rep may run', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    post.mockResolvedValue({ data: { data: { result: { clone_id: 8 } } } });
    offered('order', REP, true);
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'clone_record' } });
    await waitFor(() => expect(post).toHaveBeenCalledWith('/wcapi/order/7/clone/', { include_children: true }));
  });
});
