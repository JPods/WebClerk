// @vitest-environment jsdom
// Lock, Unlock and Unjournalize had no button on any screen, yet the server's refusals tell a person "unlock it
// first" and "unjournalize it, with a reason" (walk-through J1, J2, J5; 2026-12-29). They are in the Workflow list,
// for the roles the server takes them from, and each asks for the reason the server requires.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { Provider } from 'react-redux';
import { configureStore } from '@reduxjs/toolkit';
import { MemoryRouter } from 'react-router-dom';

const { post, rights } = vi.hoisted(() => ({ post: vi.fn(), rights: { edit: true } }));
vi.mock('@/api/axios', () => ({ default: { post }, authClient: {} }));
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({ hasModelAccess: (_m: string, right: string) => right !== 'edit' || rights.edit }) }));

import WorkflowSelect, { ACTION_CONFIGS } from '../WorkflowSelect';

const toast = vi.fn();
const open = (modelName: string, record: Record<string, unknown>, user: Record<string, unknown>, more: Record<string, unknown> = {}) => {
  const store = configureStore({ reducer: { auth: () => ({ user }), toast: (state: unknown = null, action: any) => { if (action.type === 'toast/showToast') toast(action.payload); return state; } } });
  render(<MemoryRouter><Provider store={store}><WorkflowSelect modelName={modelName} record={{ id: 7, ...record }} {...more} /></Provider></MemoryRouter>);
  return screen.queryAllByRole('option').map((o) => (o as HTMLOptionElement).value).filter(Boolean);
};
const choose = (key: string) => fireEvent.change(screen.getByRole('combobox'), { target: { value: key } });
const has = (model: string, key: string) => (ACTION_CONFIGS[model] || []).some((a) => a.key === key);
afterEach(() => { cleanup(); vi.restoreAllMocks(); post.mockReset(); toast.mockReset(); rights.edit = true; });

describe('which documents offer them', () => {
  it('Lock and Unlock: the five the server locks (document_lock.LOCKABLE_MODELS), and no other', () => {
    const lockable = ['quote', 'order', 'invoice', 'purchase', 'receipt'];
    expect(Object.keys(ACTION_CONFIGS).filter((m) => has(m, 'lock')).sort()).toEqual([...lockable].sort());
    expect(Object.keys(ACTION_CONFIGS).filter((m) => has(m, 'unlock')).sort()).toEqual([...lockable].sort());
  });
  it('Unjournalize: the five the server unjournalizes (journal_commands.UNJOURNALIZE_MODELS), and no other', () => {
    expect(Object.keys(ACTION_CONFIGS).filter((m) => has(m, 'unjournalize')).sort())
      .toEqual(['cash', 'invoice', 'purchase', 'receipt', 'workorder']);
  });
});

describe('Lock', () => {
  it('is offered to a role that may change the document, on one that is not locked', () => {
    expect(open('invoice', { status: 'released' }, { role: 'sales' }, { mayEdit: true })).toContain('lock');
  });
  it.each([
    ['the role does not edit the model', { status: 'released' }, false, true],
    ['this person may not change this record', { status: 'released' }, true, false],
    ['it is locked already', { status: 'locked' }, true, true],
  ])('is not offered when %s', (_why, record, edits, mayEdit) => {
    rights.edit = edits;
    expect(open('invoice', record, { role: 'sales' }, { mayEdit })).not.toContain('lock');
  });
  it('asks why, saves unsaved edits first, sends the reason and reloads the record', async () => {
    vi.spyOn(window, 'prompt').mockReturnValue(' customer disputes it ');
    post.mockResolvedValue({ data: { data: { result: { id: 7, status: 'locked' } } } });
    const onSaveFirst = vi.fn(async () => true); const onRefresh = vi.fn();
    open('invoice', { status: 'released' }, { role: 'sales' }, { mayEdit: true, onSaveFirst, onRefresh });
    choose('lock');
    await waitFor(() => expect(post).toHaveBeenCalledWith('/wcapi/invoice/7/lock/', { reason: 'customer disputes it' }));
    expect(onSaveFirst).toHaveBeenCalled();
    await waitFor(() => expect(onRefresh).toHaveBeenCalled());
    expect(toast).toHaveBeenCalledWith({ message: 'Locked.', type: 'success' });
  });
  it.each([null, '  '])('sends nothing when the person gives no reason (%j)', async (answer) => {
    const asked = vi.spyOn(window, 'prompt').mockReturnValue(answer);
    open('order', { status: 'released' }, { role: 'sales' }, { mayEdit: true });
    choose('lock');
    await waitFor(() => expect(asked).toHaveBeenCalled());
    expect(post).not.toHaveBeenCalled();
  });
});

describe('Unlock', () => {
  it.each([['admin', {}, true], ['superuser', { is_superuser: true }, true], ['accounting', {}, false], ['sales', {}, false]])(
    '%s on a locked receipt: offered %s', (role, more, offered) => {
      expect(open('receipt', { status: 'locked' }, { role, ...more }, { mayEdit: false }).includes('unlock')).toBe(offered);
    });
  it('is not offered on a document that is not locked', () => {
    expect(open('receipt', { status: 'released' }, { role: 'admin' })).not.toContain('unlock');
  });
  it('asks why and sends the reason', async () => {
    vi.spyOn(window, 'prompt').mockReturnValue('dispute settled');
    post.mockResolvedValue({ data: { data: { result: { id: 7, status: 'released' } } } });
    open('receipt', { status: 'locked' }, { role: 'admin' });
    choose('unlock');
    await waitFor(() => expect(post).toHaveBeenCalledWith('/wcapi/receipt/7/unlock/', { reason: 'dispute settled' }));
    await waitFor(() => expect(toast).toHaveBeenCalledWith({ message: 'Unlocked.', type: 'success' }));
  });
});

describe('Unjournalize', () => {
  it.each([['accounting', true], ['admin', true], ['sales', false], ['warehouse', false]])(
    '%s on a journalized invoice: offered %s', (role, offered) => {
      expect(open('invoice', { status: 'released', dt_journaled: 1767000000000 }, { role }).includes('unjournalize')).toBe(offered);
    });
  it.each(['invoice', 'cash', 'receipt', 'workorder', 'purchase'])('is not offered on a %s that is not journalized', (model) => {
    expect(open(model, { status: 'released', dt_journaled: 0 }, { role: 'accounting' })).not.toContain('unjournalize');
  });
  it('asks why, sends the reason, and says how many journal rows were reversed', async () => {
    vi.spyOn(window, 'prompt').mockReturnValue('posted to the wrong customer');
    post.mockResolvedValue({ data: { data: { result: { id: 7, reversed: 4, reason: 'posted to the wrong customer' } } } });
    const onRefresh = vi.fn();
    open('cash', { status: 'complete', dt_journaled: 1767000000000 }, { role: 'accounting' }, { onRefresh });
    choose('unjournalize');
    await waitFor(() => expect(post).toHaveBeenCalledWith('/wcapi/cash/7/unjournalize/', { reason: 'posted to the wrong customer' }));
    await waitFor(() => expect(onRefresh).toHaveBeenCalled());
    expect(toast).toHaveBeenCalledWith({ message: 'Unjournalized: 4 journal rows reversed.', type: 'success' });
  });
  it("shows the server's sentence when it refuses", async () => {
    vi.spyOn(window, 'prompt').mockReturnValue('why');
    post.mockRejectedValue({ response: { status: 409, data: { message: 'receipt 7 is not journalized.', error: { code: 'not_journalized' } } } });
    open('receipt', { dt_journaled: 1767000000000 }, { role: 'accounting' });
    choose('unjournalize');
    await waitFor(() => expect(toast).toHaveBeenCalledWith({ message: 'receipt 7 is not journalized.', type: 'error' }));
  });
});
