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
    await waitFor(() => expect(post).toHaveBeenCalledWith('/wcapi/order/7/clone/', { include_children: true, include_comments: false }));
  });
});

// Bill, 2026-12-30, Q885: "when a transaction is cloned users should be asked if comments are to be cloned."
describe('Clone asks whether the comments go along', () => {
  const COMMENTS = { public: [{ mgs: 'Leave at the side door', user: 'Sam Sales' }], process: [] };
  const clone = (modelName: string, record: Record<string, unknown>, answers: boolean[]) => {
    const asked = vi.spyOn(window, 'confirm');
    asked.mockReset();
    answers.forEach((answer) => asked.mockReturnValueOnce(answer));
    post.mockReset();
    post.mockResolvedValue({ data: { data: { result: { clone_id: 8, model_name: modelName, comments_cloned: 0 } } } });
    role.rights = SALES;
    render(<MemoryRouter><Provider store={configureStore({ reducer: { auth: () => ({ user: { role: 'sales' } }) } })}>
      <WorkflowSelect modelName={modelName} record={record} mayEdit /></Provider></MemoryRouter>);
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'clone_record' } });
    return asked;
  };
  afterEach(() => vi.restoreAllMocks());

  it.each(['order', 'quote', 'invoice'])('asks on a %s with comments, and sends yes', async (model) => {
    const asked = clone(model, { id: 7, comments: COMMENTS }, [true, true]);
    await waitFor(() => expect(post).toHaveBeenCalledWith(`/wcapi/${model}/7/clone/`, { include_children: true, include_comments: true }));
    expect(asked).toHaveBeenCalledTimes(2);
    expect(String(asked.mock.calls[0][0])).toContain("today's costs and prices");
    expect(String(asked.mock.calls[0][0])).toContain("each line's discount is kept");
    expect(String(asked.mock.calls[0][0])).toContain(`as on a new ${model} for this customer today`);
    expect(String(asked.mock.calls[1][0])).toContain(`Copy the comments of this ${model}`);
  });
  it('asks when only a line has comments, and says the lines are included (Q898)', async () => {
    const asked = clone('order', { id: 7, comments: { public: [] }, lines: [{ id: 1 }, { id: 2, comments: COMMENTS }] }, [true, true]);
    await waitFor(() => expect(post).toHaveBeenCalledWith('/wcapi/order/7/clone/', { include_children: true, include_comments: true }));
    expect(asked).toHaveBeenCalledTimes(2);
    expect(String(asked.mock.calls[1][0])).toContain('Copy the comments of this order and of its lines');
  });
  it('sends no when the person answers no, and still makes the copy', async () => {
    const asked = clone('order', { id: 7, comments: COMMENTS }, [true, false]);
    await waitFor(() => expect(post).toHaveBeenCalledWith('/wcapi/order/7/clone/', { include_children: true, include_comments: false }));
    expect(asked).toHaveBeenCalledTimes(2);
  });
  it.each([
    ['no comments field', { id: 7 }],
    ['empty channels', { id: 7, comments: { public: [], private: [] } }],
    ['only the line that says it was emailed', { id: 7, comments: { process: [{ mgs: 'Emailed', source: 'email' }] } }],
  ])('does not ask when there is nothing to copy: %s', async (_what, record) => {
    const asked = clone('order', record, [true]);
    await waitFor(() => expect(post).toHaveBeenCalledWith('/wcapi/order/7/clone/', { include_children: true, include_comments: false }));
    expect(asked).toHaveBeenCalledTimes(1);
  });
  it('makes nothing when the person cancels the copy itself, and does not ask about comments', async () => {
    const asked = clone('order', { id: 7, comments: COMMENTS }, [false]);
    await new Promise((done) => setTimeout(done, 20));
    expect(post).not.toHaveBeenCalled();
    expect(asked).toHaveBeenCalledTimes(1);
  });
});
