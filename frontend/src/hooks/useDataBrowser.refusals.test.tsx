/**
 * useDataBrowser — a refusal from the server is said on the screen (scrub F3 and F6, 2026-12-29).
 *
 * The list pane's Delete asked once and dropped a 409 as an unhandled rejection: a person deleted a journalized
 * invoice, confirmed, and nothing happened and nothing was said. The staff field grid's Save wrote its refusal to
 * the console only. Both now show the server's own sentence in an error toast, which stays, as the form's save does.
 */
import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

const api = vi.hoisted(() => ({ saveRecord: vi.fn(), deleteRecord: vi.fn() }));
const dispatch = vi.hoisted(() => vi.fn());
const ROWS = [{ id: 5, ida: 'INV-5', name: 'five', status: 'released' }, { id: 6, ida: 'INV-6', name: 'six', status: 'released' }];
const DEFINITION = { id: 41, parent_model: 'widget',
  config: { layout: { list: { default: { columns: [{ field: 'name', width: 120 }] } }, detail: { default: { fields: ['name', 'status'] } } } } };

vi.mock('@/api/wcapi', async (real) => ({
  refusedFrom: (await real<any>()).refusedFrom,
  getModelNames: async () => ({ model_names: ['widget'] }),
  getModelDetail: async () => ({ model: { fields: [{ name: 'name' }, { name: 'status' }] } }),
  getRecords: async (model: string, params: Record<string, unknown>) =>
    (model === 'setting' && params.purpose === 'wc:model' ? { results: [DEFINITION] } : { results: ROWS, total: ROWS.length }),
  getRecord: async (_m: string, id: number) => ({ record: ROWS.find((r) => r.id === id) }),
  saveRecord: (...a: unknown[]) => api.saveRecord(...a),
  deleteRecord: (...a: unknown[]) => api.deleteRecord(...a),
  manageAction: async () => ({}),
  RecordNotFound: class extends Error {},
}));
vi.mock('@/api/everyRecord', () => ({ readEveryPage: async () => [] }));
vi.mock('@/hooks/useSchemaFormats', () => ({ useSchemaFormats: () => ({}) }));
vi.mock('@/utils/contactUI', () => ({ getUI: async () => null, setUI: async () => undefined }));
vi.mock('@/utils/formatting', async (original) => ({
  ...(await original<typeof import('@/utils/formatting')>()),
  companyFormatting: async () => ({}),
}));
vi.mock('react-redux', () => ({
  useSelector: (pick: (s: unknown) => unknown) => pick({ auth: { user: { id: 1, is_superuser: true } } }),
  useDispatch: () => dispatch,
}));

import { useDataBrowser } from './useDataBrowser';

const SENTENCE = 'invoice INV-5 is journalized: make a credit memo for it, or unjournalize it, with a reason.';
const refusal = { response: { status: 409, data: { success: false, message: SENTENCE, error: { code: 'must_be_reversed', details: { status: 'released' } } } } };

async function browserWithRow5() {
  const hook = renderHook(() => useDataBrowser(true, 'widget'), {
    wrapper: ({ children }: { children: React.ReactNode }) => <MemoryRouter initialEntries={['/db?model=widget']}>{children}</MemoryRouter>,
  });
  await waitFor(() => expect(hook.result.current.records.length).toBe(2));
  act(() => { hook.result.current.setSelectedId(5); });
  await waitFor(() => expect(hook.result.current.selectedRecord?.id).toBe(5));
  return hook;
}
const toasts = () => dispatch.mock.calls.map(([action]) => action?.payload).filter((p) => p?.message);

let confirmed: ReturnType<typeof vi.spyOn>;
beforeEach(() => {
  api.saveRecord.mockReset(); api.deleteRecord.mockReset(); dispatch.mockClear();
  confirmed = vi.spyOn(window, 'confirm').mockReturnValue(true);
  window.history.pushState({}, '', '/db?model=widget');
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); window.history.pushState({}, '', '/'); });

describe('the list pane says what the server refused', () => {
  it('Delete asks twice, naming the record, before anything is sent', async () => {
    api.deleteRecord.mockResolvedValue({});
    const hook = await browserWithRow5();
    confirmed.mockReturnValueOnce(true).mockReturnValueOnce(false);
    await act(async () => { await hook.result.current.handleDeleteRecord(); });
    expect(confirmed.mock.calls.map((call: unknown[]) => call[0])).toEqual(['Delete widget INV-5?', 'CONFIRM: Permanently delete widget INV-5. This cannot be undone.']);
    expect(api.deleteRecord).not.toHaveBeenCalled();
    expect(hook.result.current.records.length).toBe(2);
  });

  it('Delete, confirmed twice, deletes and moves to the next row', async () => {
    api.deleteRecord.mockResolvedValue({});
    const hook = await browserWithRow5();
    await act(async () => { await hook.result.current.handleDeleteRecord(); });
    expect(api.deleteRecord).toHaveBeenCalledWith('widget', 5);
    expect(hook.result.current.records.map((r) => r.id)).toEqual([6]);
    expect(toasts()).toEqual([]);
  });

  it("a refused Delete shows the server's sentence in a toast that stays, and the record stays", async () => {
    api.deleteRecord.mockRejectedValue(refusal);
    const hook = await browserWithRow5();
    await act(async () => { await hook.result.current.handleDeleteRecord(); });
    expect(toasts()).toEqual([{ message: `Not deleted: ${SENTENCE}`, type: 'error' }]);
    expect(hook.result.current.records.length).toBe(2);
    expect(hook.result.current.selectedId).toBe(5);
  });

  it("a refused Save in the field grid shows the server's sentence, and the edit stays unsaved", async () => {
    api.saveRecord.mockRejectedValue(refusal);
    const hook = await browserWithRow5();
    act(() => { hook.result.current.updateField('status', 'void'); });
    await act(async () => { expect(await hook.result.current.handleSaveRecord()).toBe(false); });
    expect(api.saveRecord).toHaveBeenCalledTimes(1);
    expect(toasts()).toEqual([{ message: `Save failed: ${SENTENCE}`, type: 'error' }]);
    expect(hook.result.current.isDirty).toBe(true);
  });

  it('Discard in the field grid shows the record as the server gave it, and nothing is left to save', async () => {
    const hook = await browserWithRow5();
    act(() => { hook.result.current.updateField('status', 'void'); });
    expect(hook.result.current.selectedRecord?.status).toBe('void');
    act(() => { hook.result.current.discardRecordEdits(); });
    expect(hook.result.current.selectedRecord).toEqual(ROWS[0]);
    expect([hook.result.current.selectedId, hook.result.current.isDirty]).toEqual([5, false]);
  });
});
