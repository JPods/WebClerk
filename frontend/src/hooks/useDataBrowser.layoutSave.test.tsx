/**
 * useDataBrowser — when a layout is saved, and when it is not.
 *
 * Two defects (review of fix/w5, 2026-12-25): looking at a saved layout wrote its columns over
 * config.layout.list.default.columns, the list every user of the model starts from; and a save asked for
 * while the list showed the layout its link named (?layout=) was dropped without a word.
 */
import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

const saveRecord = vi.fn<(...args: unknown[]) => Promise<object>>(async () => ({}));
const dispatch = vi.fn();
const DEFINITION = {
  id: 41,
  parent_model: 'widget',
  config: { layout: { list: {
    default: { columns: [{ field: 'name', width: 120 }] },
    cleanup: { columns: [{ field: 'status', width: 80 }] },
  }, detail: { default: { fields: ['name'] } } } },
};

vi.mock('@/api/wcapi', () => ({
  getModelNames: async () => ({ model_names: ['widget'] }),
  getModelDetail: async () => ({ model: { fields: [{ name: 'name' }, { name: 'status' }] } }),
  getRecords: async (model: string, params: Record<string, unknown>) =>
    (model === 'setting' && params.purpose === 'wc:model' ? { results: [DEFINITION] } : { results: [], total: 0 }),
  getRecord: async () => ({}),
  saveRecord: (...a: unknown[]) => saveRecord(...a),
  deleteRecord: async () => ({}),
  getAllWorkbenchFieldsSettings: async () => [],
  manageAction: async () => ({}),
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

import { urlLayoutSaveRefusal, useDataBrowser } from './useDataBrowser';

const VIEW = { name: 'mine', list: [{ field: 'status', width: 60 }], detail: [{ field: 'name' }], listWidths: { status: 60 } };

async function browserAt(url: string) {
  window.history.pushState({}, '', url);
  const hook = renderHook(() => useDataBrowser(true, 'widget'), {
    wrapper: ({ children }: { children: React.ReactNode }) => <MemoryRouter initialEntries={[url]}>{children}</MemoryRouter>,
  });
  await waitFor(() => expect(hook.result.current.workbenchSetting?.list?.length).toBeTruthy());
  return hook;
}
const toasts = () => dispatch.mock.calls.map(([action]) => action?.payload).filter((p) => p?.message);

beforeEach(() => { saveRecord.mockClear(); dispatch.mockClear(); vi.spyOn(window, 'confirm').mockReturnValue(true); });
afterEach(() => { cleanup(); vi.restoreAllMocks(); window.history.pushState({}, '', '/'); });

describe('useDataBrowser — saving a layout', () => {
  it('looking at a saved layout shows it and saves nothing', async () => {
    const hook = await browserAt('/db?model=widget');
    await act(async () => { await hook.result.current.loadView(VIEW); });
    expect(hook.result.current.activeViewName).toBe('mine');
    expect(hook.result.current.workbenchSetting?.list).toEqual(VIEW.list);
    expect(saveRecord).not.toHaveBeenCalled();
  });

  it('saving a layout by name does save, the named views with it', async () => {
    const hook = await browserAt('/db?model=widget');
    await act(async () => { await hook.result.current.saveView('mine', ['status'], 'list'); });
    expect(saveRecord).toHaveBeenCalledTimes(1);
    const [model, ops] = saveRecord.mock.calls[0] as [string, Record<string, { value: { name: string }[] }>];
    expect([model, ops.id]).toEqual(['setting', 41]);
    expect(ops['config.db.views'].value.map((v) => v.name)).toContain('mine');
    expect(toasts()).toEqual([]);
  });

  it('under a layout its link named, a save is refused with the reason on screen, and nothing is written', async () => {
    const hook = await browserAt('/db?model=widget&layout=cleanup');
    expect(hook.result.current.workbenchSetting?.list?.map((f) => (typeof f === 'string' ? f : f.field))).toEqual(['status']);
    const said = { type: 'error', message: urlLayoutSaveRefusal('cleanup') };

    await act(async () => { await hook.result.current.saveView('mine', ['name'], 'list'); });
    expect(toasts()).toEqual([said]);
    expect(hook.result.current.activeViewName).not.toBe('mine');       // the screen does not claim it was saved
    await act(async () => { await hook.result.current.toggleField('list', 'name'); });
    await act(async () => { await hook.result.current.deleteView('mine'); });
    expect(toasts()).toEqual([said, said, said]);
    expect(saveRecord).not.toHaveBeenCalled();
    expect(said.message).toMatch(/^Not saved: .*"cleanup"/);
  });
});
