/**
 * A record's form asks for its edit hold only when the record has been read and the server said this login may edit
 * it (may_edit, read with the record). A rep opening a project or an invoice it only reads sent POST .../hold/,
 * answered 403 edit_not_permitted; the address of a record it is not shown sent a hold answered 404 (browser walks
 * 2026-12-30 and 31, defect 26). A login that may edit takes its hold as before, once the record is in.
 * The hook under useRecordForm is the real useEditHold; only the two request layers are stood in for.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';

const post = vi.fn();
vi.mock('@/api/axios', () => ({ default: { post: (...a: any[]) => post(...a) } }));
const getRecord = vi.fn();
vi.mock('@/api/wcapi', () => {
  class RecordNotFound extends Error {}
  return { getRecord: (...a: any[]) => getRecord(...a), RecordNotFound, saveRecord: vi.fn(), saveTransactionWithLines: vi.fn(), newRecord: vi.fn() };
});
const dispatch = () => undefined;
vi.mock('react-redux', () => ({ useDispatch: () => dispatch }));
vi.mock('@/store/slices/toastSlice', () => ({ showToast: (x: any) => x }));
vi.mock('@/context/WindowManagerContext', () => ({ useWindowManager: () => ({ ensureWindow: vi.fn(), closeWindow: vi.fn() }) }));
vi.mock('@/utils/jsonLimits', () => ({
  jsonLimitsLoaded: () => null, loadJsonLimits: () => Promise.resolve(null),
  checkJsonLimits: () => [], describeJsonLimitProblems: () => '',
}));
vi.mock('@/utils/windowChannel', () => ({ windowChannel: { on: () => () => {}, send: () => {} } }));

import { RecordNotFound } from '@/api/wcapi';
import { useRecordForm } from './useRecordForm';

const layout: any = { model: 'project', family: 'core', sections: [{ type: 'header', columns: [] }], edit_rules: {} };
const mine = { data: { data: { result: { mine: true, holder: { contact_id: 1, name: 'Sam Sales' }, until: '2026-12-31T15:00:00Z', minutes: 15 } } } };
const sent = () => post.mock.calls.map(([url]) => url as string);
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 5)); });

beforeEach(() => { post.mockReset(); post.mockResolvedValue(mine); getRecord.mockReset(); });
afterEach(async () => { cleanup(); await settle(); });

describe('the edit hold a record form asks for', () => {
  it('a record this login only reads: no hold is asked, and none is given back on leaving', async () => {
    getRecord.mockResolvedValue({ record: { id: 1, name: 'Listed project' }, may_edit: false });
    const hook = renderHook(() => useRecordForm({ modelName: 'project', recordId: 1, layout }));
    await waitFor(() => expect(hook.result.current.loading).toBe(false));
    await settle();
    expect(hook.result.current.data.name).toBe('Listed project');
    expect(hook.result.current.canEdit).toBe(false);
    hook.unmount();
    await settle();
    expect(sent()).toEqual([]);
  });

  it('the address of a record this login is not shown: the read says so, and no hold is asked', async () => {
    getRecord.mockRejectedValue(new (RecordNotFound as any)('action', 12));
    const hook = renderHook(() => useRecordForm({ modelName: 'action', recordId: 12, layout }));
    await waitFor(() => expect(hook.result.current.loading).toBe(false));
    await settle();
    expect(hook.result.current.data).toBeNull();
    hook.unmount();
    await settle();
    expect(sent()).toEqual([]);
  });

  it('nothing is asked before the record itself has been read', async () => {
    let answer: (v: any) => void = () => undefined;
    getRecord.mockReturnValue(new Promise((r) => { answer = r; }));
    const hook = renderHook(() => useRecordForm({ modelName: 'order', recordId: 188, layout }));
    await settle();
    expect(sent()).toEqual([]);
    await act(async () => { answer({ record: { id: 188 }, may_edit: true }); });
    await waitFor(() => expect(sent()).toEqual(['/wcapi/order/188/hold/']));
    hook.unmount();
  });

  it('a record this login may edit: the hold is taken once it is read, and given back on leaving, as before', async () => {
    getRecord.mockResolvedValue({ record: { id: 188 }, may_edit: true });
    const hook = renderHook(() => useRecordForm({ modelName: 'order', recordId: 188, layout }));
    await waitFor(() => expect(sent()).toEqual(['/wcapi/order/188/hold/']));
    expect(hook.result.current.canEdit).toBe(true);
    hook.unmount();
    await waitFor(() => expect(sent()).toEqual(['/wcapi/order/188/hold/', '/wcapi/order/188/release/']));
  });

  it('Discard keeps the hold: the form stays open for edit', async () => {
    getRecord.mockResolvedValue({ record: { id: 188, name: 'Stored' }, may_edit: true });
    const hook = renderHook(() => useRecordForm({ modelName: 'order', recordId: 188, layout, autoEdit: true }));
    await waitFor(() => expect(sent()).toEqual(['/wcapi/order/188/hold/']));
    act(() => hook.result.current.setField('name', 'Typed'));
    act(() => hook.result.current.cancel());
    await settle();
    expect([hook.result.current.currentData.name, hook.result.current.isEditing]).toEqual(['Stored', true]);
    expect(sent()).toEqual(['/wcapi/order/188/hold/']);
    hook.unmount();
  });

  it('moving from a record it may edit to one it only reads takes no hold for the second', async () => {
    getRecord.mockImplementation((_m: string, id: number) => Promise.resolve({ record: { id }, may_edit: id === 188 }));
    const hook = renderHook(({ id }) => useRecordForm({ modelName: 'order', recordId: id, layout }), { initialProps: { id: 188 } });
    await waitFor(() => expect(sent()).toEqual(['/wcapi/order/188/hold/']));
    hook.rerender({ id: 189 });
    await waitFor(() => expect(hook.result.current.data?.id).toBe(189));
    await settle();
    expect(sent()).toEqual(['/wcapi/order/188/hold/', '/wcapi/order/188/release/']);
    hook.unmount();
  });
});
