/**
 * useRecordForm — the one record-form state (plan 101 step 2). Written before the hook.
 */
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { createElement } from 'react';
import { act, renderHook, waitFor } from '@testing-library/react';
import { WindowInFront } from '@/context/WindowInFrontContext';

const api = {
  getRecord: vi.fn(), saveRecord: vi.fn(), saveTransactionWithLines: vi.fn(),
  newRecord: vi.fn(),
};
vi.mock('@/api/wcapi', () => ({
  getRecord: (...a: any[]) => api.getRecord(...a),
  saveRecord: (...a: any[]) => api.saveRecord(...a),
  saveTransactionWithLines: (...a: any[]) => api.saveTransactionWithLines(...a),
  newRecord: (...a: any[]) => api.newRecord(...a),
}));
const toasts: any[] = [];
const dispatch = (x: any) => toasts.push(x);   // one function: a new one each render refetches forever
vi.mock('react-redux', () => ({ useDispatch: () => dispatch }));
vi.mock('@/store/slices/toastSlice', () => ({ showToast: (x: any) => x }));
const windows = { ensureWindow: vi.fn(), closeWindow: vi.fn() };
vi.mock('@/context/WindowManagerContext', () => ({ useWindowManager: () => windows }));
vi.mock('@/hooks/useEditHold', () => ({ useEditHold: () => ({ heldBy: null, touch: () => {} }) }));
vi.mock('@/utils/jsonLimits', () => ({
  jsonLimitsLoaded: () => null, loadJsonLimits: () => Promise.resolve(null),
  checkJsonLimits: () => [], describeJsonLimitProblems: () => '',
}));
vi.mock('@/utils/windowChannel', () => ({ windowChannel: { on: () => () => {}, send: () => {} } }));

import { movedElsewhere, useRecordForm, editTierOf, nestedWrite, repriceNote } from './useRecordForm';

const contactLayout: any = { model: 'contact', family: 'core', sections: [{ type: 'header', columns: [] }],
  edit_rules: { status_field: 'status', locked_statuses: ['canceled'] } };
const orderLayout: any = { model: 'order', family: 'sell',
  sections: [{ type: 'header', columns: [] }, { type: 'line_card', family: 'sell' }],
  edit_rules: { status_field: 'status', closed_statuses: ['complete', 'canceled'], pend_statuses: ['released'] } };

beforeEach(() => {
  Object.values(api).forEach((f) => f.mockReset());
  toasts.length = 0;
  api.saveRecord.mockResolvedValue({});
  api.saveTransactionWithLines.mockResolvedValue({});
});

async function load(modelName: string, record: any, layout: any) {
  api.getRecord.mockResolvedValue({ record, may_edit: true });
  const hook = renderHook(() => useRecordForm({ modelName, recordId: record.id, layout }));
  await waitFor(() => expect(hook.result.current.loading).toBe(false));
  return hook;
}

describe('useRecordForm', () => {
  it('saves only the fields that changed, with the derived attention', async () => {
    const { result } = await load('contact', { id: 7, version: 3, name_first: 'Al', name_last: '', attention: 'Al', status: 'active' }, contactLayout);
    act(() => result.current.startEdit());
    act(() => result.current.setField('name_last', 'Jones'));
    expect(result.current.editData.attention).toBe('Al Jones');
    await act(() => result.current.save());
    expect(api.saveRecord).toHaveBeenCalledWith('contact', { id: 7, version: 3, name_last: 'Jones', attention: 'Al Jones' });
    expect(api.saveTransactionWithLines).not.toHaveBeenCalled();
    expect(result.current.isEditing).toBe(false);
  });

  it('picking the party saves the pick at once and reloads, staying in edit (106 rule 3)', async () => {
    const record = { id: 21, version: 1, status: 'planned', totals: { total: 0 }, lines: [] };
    const { result } = await load('order', record, orderLayout);
    act(() => result.current.startEdit());
    act(() => result.current.setField('customer', 5));
    await waitFor(() => expect(api.saveRecord).toHaveBeenCalledWith('order', { id: 21, version: 1, customer: 5 }));
    await waitFor(() => expect(api.getRecord).toHaveBeenCalledTimes(2));   // the reload: the server's fill
    expect(result.current.isEditing).toBe(true);
    expect(toasts[toasts.length - 1]?.message).toBe('Customer applied');
  });

  // Live test 2026-12-31: an order with an invoice kept the refused customer's number over the old customer's name.
  it('a refused party pick is put back, and the other edits stay and can be saved', async () => {
    const record = { id: 144, version: 1, status: 'planned', customer: 5613, note: '', totals: { total: 0 }, lines: [] };
    const { result } = await load('order', record, orderLayout);
    act(() => result.current.startEdit());
    act(() => result.current.setField('note', 'call first'));
    api.saveRecord.mockRejectedValueOnce({ response: { data: { message: 'This order has 1 invoice (1053-inv), so its customer was not changed' } } });
    act(() => result.current.setField('customer', 5612));
    await waitFor(() => expect(result.current.editData.customer).toBe(5613));
    expect(toasts[toasts.length - 1]?.message).toContain('so its customer was not changed');
    expect([result.current.isEditing, result.current.editData.note]).toEqual([true, 'call first']);
    await act(async () => { expect(await result.current.save()).toBe(true); });
    const sent = api.saveRecord.mock.calls[api.saveRecord.mock.calls.length - 1][1];
    expect(sent.note).toBe('call first');
    expect('customer' in sent).toBe(false);
  });

  it('a refused bill-to or ship-to pick is not sent again by the next save', async () => {
    const { result } = await load('order', { id: 144, version: 1, status: 'planned', customer: 5613, totals: { total: 0 }, lines: [] }, orderLayout);
    act(() => result.current.startEdit());
    api.saveRecord.mockRejectedValueOnce({ response: { data: { message: 'Not theirs' } } });
    act(() => result.current.pickPartyFrom('ship_to', 'contact', 9));
    await waitFor(() => expect(toasts[toasts.length - 1]?.message).toBe('Save failed: Not theirs'));
    await waitFor(() => expect('_party_from' in result.current.editData).toBe(false));
    expect(result.current.hasChanges).toBe(false);
  });

  it('tells the person what the party pick repriced (106 rule 5)', async () => {
    api.saveRecord.mockResolvedValue({ messages: [{ repriced: [{ line: 1, old: 100, new: 75 }, { line: 2, old: 100, new: 75 }], kept: [{ line: 3, why: 'fixed' }], price_level: 'wholesale' }] });
    const record = { id: 22, version: 1, status: 'planned', totals: { total: 0 }, lines: [] };
    const { result } = await load('order', record, orderLayout);
    act(() => result.current.startEdit());
    act(() => result.current.setField('customer', 5));
    await waitFor(() => expect(api.saveRecord).toHaveBeenCalled());
    await waitFor(() => expect(toasts[toasts.length - 1]?.message).toBe('Customer applied. 2 lines repriced to wholesale, 1 kept'));
    expect(repriceNote(['plain text'])).toBe('');
  });

  it('writes a dotted field into its envelope', () => {
    expect(nestedWrite({ config: { ship_to: { city: 'x' } } }, 'config.ship_to.company', 'Acme'))
      .toEqual({ config: { ship_to: { city: 'x', company: 'Acme' } } });
  });

  it('sends touched lines and identifies a removed saved line with _delete', async () => {
    const record = { id: 20, version: 1, status: 'planned', totals: { total: 10 },
      lines: [{ id: 1, line_number: 1, quantity: { ordered: 1 } }, { id: 2, line_number: 2, quantity: { ordered: 2 } }] };
    const { result } = await load('order', record, orderLayout);
    act(() => result.current.startEdit());
    act(() => result.current.setLines([
      { id: 1, line_number: 1, quantity: { ordered: 5 }, _dirty: true } as any,
      { id: 2, line_number: 2, quantity: { ordered: 2 }, _removed: true } as any,   // the line card marks a removal
      { line_number: 3, quantity: { ordered: 1 }, price: {}, notes: '', _new: true } as any,
    ]));
    await act(() => result.current.save());
    const [model, payload] = api.saveTransactionWithLines.mock.calls[0];
    expect(model).toBe('order');
    expect(payload.id).toBe(20);
    expect(payload.lines).toEqual([
      { id: 1, quantity: { ordered: 5 }, _dirty: true },
      { line_number: 3, quantity: { ordered: 1 }, _new: true },
      { id: 2, _delete: true },
    ]);
    expect(payload).not.toHaveProperty('totals');
    expect(api.saveRecord).not.toHaveBeenCalled();
  });

  // ── Totals while editing: the browser's engine (readme 107) ──
  const priced = { id: 30, version: 1, status: 'planned', finance: { sales_tax_rate: 10 },
    totals: { total: 0, amount: 0, received: 0, adjusted: 0 }, calc_context: { tax_policy: {}, shipping_services: [], customer_exempt: false },
    lines: [{ id: 1, line_number: 1, line_type: 'product', quantity: { active: 1 }, price: { unit: 8.575, precision: 2 }, cost: { unit: 1 } }] };

  it('computes the totals it shows while editing, half-up, without asking the server', async () => {
    const { result } = await load('order', priced, orderLayout);
    act(() => result.current.startEdit());
    expect(result.current.currentData.totals.amount).toBe(8.58);    // the 8.575 drift, the server's way
    expect(result.current.currentData.totals.tax).toBe(0.86);
    expect(result.current.currentData.totals.total).toBe(9.44);
    expect(result.current.currentData.lines[0].totals.discounted_unit).toBe(8.58);
    expect(result.current.previewError).toBeNull();
    expect(api.getRecord).toHaveBeenCalledTimes(1);                 // the record, nothing else
    act(() => result.current.setLines([{ ...priced.lines[0], quantity: { active: 3 }, _dirty: true } as any]));
    expect(result.current.currentData.totals.amount).toBe(25.74);
    expect(result.current.editData.totals).toEqual(priced.totals);  // the preview never enters the edit copy
  });

  it('reports the figures it showed as _totals_preview and says what the server answered', async () => {
    api.saveTransactionWithLines.mockResolvedValue({ messages: ['The total shown while editing was 9.44; the save computed 9.50. The saved figures stand.'] });
    const { result } = await load('order', priced, orderLayout);
    act(() => result.current.startEdit());
    act(() => result.current.setLines([{ ...priced.lines[0], _dirty: true } as any]));
    await act(() => result.current.save());
    const [, payload] = api.saveTransactionWithLines.mock.calls[0];
    expect(payload._totals_preview).toEqual({ amount: 8.58, tax: 0.86, shipping: 0, other: 0, total: 9.44 });
    expect(payload).not.toHaveProperty('totals');
    expect(payload).not.toHaveProperty('calc_context');
    expect(toasts[toasts.length - 1].message).toContain('the save computed 9.50');
  });

  it('knows when it holds unsaved edits (what a close or reload would lose)', async () => {
    const { result } = await load('order', priced, orderLayout);
    expect(result.current.hasChanges).toBe(false);
    act(() => result.current.startEdit());
    expect(result.current.hasChanges).toBe(false);
    act(() => result.current.setField('notes', 'call first'));
    expect(result.current.hasChanges).toBe(true);
    act(() => result.current.cancel());
    expect(result.current.hasChanges).toBe(false);
  });

  // What a panel's command waits for (the adjustment's Preview and Complete; scrub F2, 2026-12-29).
  it('with auto-edit, the default, is in edit again after a save and then holds nothing unsaved', async () => {
    const stored = { id: 7, version: 3, name_first: 'Al', name_last: '', attention: 'Al', status: 'active' };
    api.getRecord.mockResolvedValue({ record: stored, may_edit: true });
    const { result } = renderHook(() => useRecordForm({ modelName: 'contact', recordId: 7, layout: contactLayout, autoEdit: true }));
    await waitFor(() => expect(result.current.isEditing).toBe(true));
    expect(result.current.hasChanges).toBe(false);
    act(() => result.current.setField('name_last', 'Jones'));
    expect(result.current.hasChanges).toBe(true);
    api.getRecord.mockResolvedValue({ record: { ...stored, version: 4, name_last: 'Jones', attention: 'Al Jones' }, may_edit: true });
    await act(async () => { await result.current.save(); });
    await waitFor(() => expect(result.current.isEditing).toBe(true));
    expect(result.current.hasChanges).toBe(false);
  });

  // The hold is given back while the person is on another page (useEditHold), so the record may have been saved
  // by someone else: it is read again when they come back. Unsaved edits keep the hold, and are never read over.
  it('reads the record again when its window comes back in front, unless edits are unsaved', async () => {
    const stored = { id: 7, version: 3, name_first: 'Al', name_last: '', attention: 'Al', status: 'active' };
    api.getRecord.mockResolvedValue({ record: stored, may_edit: true });
    let inFront = true;
    const wrapper = ({ children }: { children: React.ReactNode }) => createElement(WindowInFront.Provider, { value: inFront }, children);
    const hook = renderHook(() => useRecordForm({ modelName: 'contact', recordId: 7, layout: contactLayout, autoEdit: true }), { wrapper });
    await waitFor(() => expect(hook.result.current.isEditing).toBe(true));
    const go = async (to: boolean) => { inFront = to; hook.rerender(); await act(async () => {}); };
    expect(api.getRecord).toHaveBeenCalledTimes(1);
    await go(false);
    api.getRecord.mockResolvedValue({ record: { ...stored, version: 4, name_last: 'Smith' }, may_edit: true });
    await go(true);
    await waitFor(() => expect(hook.result.current.data.name_last).toBe('Smith'));
    expect(api.getRecord).toHaveBeenCalledTimes(2);
    act(() => hook.result.current.setField('name_first', 'Alan'));       // unsaved: away and back reads nothing
    await go(false);
    await go(true);
    expect(api.getRecord).toHaveBeenCalledTimes(2);
    expect(hook.result.current.editData.name_first).toBe('Alan');
  });

  it('reads the edit tier from the layout rules and the journal', () => {
    expect(editTierOf({ status: 'complete' }, orderLayout)).toBe('closed');
    expect(editTierOf({ status: 'released' }, orderLayout)).toBe('pend');
    expect(editTierOf({ status: 'planned' }, orderLayout)).toBe('open');
    expect(editTierOf({ status: 'planned', dt_journaled: 1 }, orderLayout)).toBe('closed');
    expect(editTierOf({ status: 'canceled' }, contactLayout)).toBe('closed');
    expect(editTierOf({ status: 'active' }, contactLayout)).toBe('open');
  });

  // ── The host enters a value and saves (the flight simulator's exercises) ──
  it('enters a line field by its path as the grid does, and tells the host why a save was refused', async () => {
    const line = { id: 1, line_number: 1, quantity: { active: 1, staged: 1, remaining: 1 } };
    api.getRecord.mockResolvedValue({ record: { id: 22, version: 1, status: 'planned', totals: {}, lines: [line] }, may_edit: true });
    let actions: any = {};
    const register = (a: any) => { actions = a; };
    const { result } = renderHook(() => useRecordForm({ modelName: 'order', recordId: 22, layout: orderLayout, onRegisterActions: register }));
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(actions.enter('lines[4].quantity.active', 3)).toBe('This order has no lines[4].quantity.active.');
    expect(actions.enter('lines[0].totals.amount', 3)).toBe('This order has no lines[0].totals.amount.');
    const before = actions.save;
    act(() => { expect(actions.enter('lines[0].quantity.active', 3)).toBeNull(); });
    expect(result.current.editData.lines[0].quantity).toEqual({ active: 3, staged: 3, remaining: 3 });
    expect(actions.save).not.toBe(before);        // the save handed over now holds the new value
    api.saveTransactionWithLines.mockRejectedValue({ response: { data: { message: 'Not enough stock.' } } });
    let why = '';
    await act(async () => { expect(await actions.save({ onRefused: (said: string) => { why = said; } })).toBe(false); });
    expect(why).toBe('Not enough stock.');
  });

  it('opens again for edit after Discard, with what was stored', async () => {
    const { result } = await load('contact', { id: 23, version: 1, name_first: 'Al', attention: 'Al', status: 'active' }, contactLayout);
    act(() => result.current.startEdit());
    act(() => result.current.setField('name_first', 'Bo'));
    act(() => result.current.cancel());
    expect(result.current.isEditing).toBe(false);
    expect(result.current.canEdit).toBe(true);
    act(() => result.current.startEdit());
    expect(result.current.isEditing).toBe(true);
    expect(result.current.editData.name_first).toBe('Al');
  });

  it('stays open for edit after Discard where the record opened so (auto_edit), and edits and saves again', async () => {
    api.getRecord.mockResolvedValue({ record: { id: 26, version: 1, name_first: 'Al', attention: 'Al', status: 'active' }, may_edit: true });
    let actions: any = {};
    const register = (a: any) => { actions = a; };
    const { result } = renderHook(() => useRecordForm({ modelName: 'contact', recordId: 26, layout: contactLayout, autoEdit: true, onRegisterActions: register }));
    await waitFor(() => expect(result.current.isEditing).toBe(true));
    act(() => result.current.setField('name_first', 'Bo'));
    expect(result.current.hasChanges).toBe(true);
    act(() => actions.cancel());                    // as the toolbar over a form beside a list calls it
    expect(result.current.currentData.name_first).toBe('Al');
    expect([result.current.hasChanges, result.current.isEditing]).toEqual([false, true]);
    act(() => result.current.setField('name_first', 'Cy'));
    await act(() => result.current.save());
    expect(api.saveRecord).toHaveBeenLastCalledWith('contact', { id: 26, version: 1, name_first: 'Cy', attention: 'Cy' });
  });

  // Workflow beside a list, and To Invoice anywhere, worked from the stored figures (live test 2027-01-01).
  it('saveEdits, as a command asks for it: saves what is typed, stays open, and says when nothing is left unsaved', async () => {
    const lines = [{ id: 1, line_number: 1, quantity: { active: 2, staged: 2, remaining: 2 } }];
    api.getRecord.mockResolvedValue({ record: { id: 157, version: 1, status: 'planned', totals: {}, lines }, may_edit: true });
    let actions: any = {};
    const register = (a: any) => { actions = a; };
    const { result } = renderHook(() => useRecordForm({ modelName: 'order', recordId: 157, layout: orderLayout, autoEdit: true, onRegisterActions: register }));
    await waitFor(() => expect(result.current.isEditing).toBe(true));
    await act(async () => { expect(await actions.saveEdits()).toBe(true); });
    expect(api.saveTransactionWithLines).not.toHaveBeenCalled();             // nothing typed, nothing sent
    act(() => { expect(actions.enter('lines[0].quantity.active', 10)).toBeNull(); });
    api.saveTransactionWithLines.mockRejectedValueOnce({ response: { data: { message: 'Not enough credit' } } });
    await act(async () => { expect(await actions.saveEdits()).toBe(false); });
    expect(toasts[toasts.length - 1]?.message).toBe('Save failed: Not enough credit');
    expect(result.current.editData.lines[0].quantity.active).toBe(10);       // still on the screen
    await act(async () => { expect(await actions.saveEdits()).toBe(true); });
    expect(api.saveTransactionWithLines.mock.calls[1][1].lines[0]).toMatchObject({ id: 1, quantity: { active: 10 } });
    expect(result.current.isEditing).toBe(true);
  });

  it('puts the lines back on Discard: a changed one, a removed one and a new one', async () => {
    const lines = [1, 2].map((id) => ({ id, line_number: id, quantity: { active: 1, staged: 1, remaining: 1 } }));
    api.getRecord.mockResolvedValue({ record: { id: 27, version: 1, status: 'planned', totals: {}, lines }, may_edit: true });
    let actions: any = {};
    const register = (a: any) => { actions = a; };
    const { result } = renderHook(() => useRecordForm({ modelName: 'order', recordId: 27, layout: orderLayout, autoEdit: true, onRegisterActions: register }));
    await waitFor(() => expect(result.current.isEditing).toBe(true));
    act(() => { expect(actions.enter('lines[0].quantity.active', 9)).toBeNull(); });
    act(() => result.current.setLines([result.current.editData.lines[0], { ...lines[1], _removed: true }, { id: -1, _new: true, _dirty: true }] as any));
    expect(result.current.hasChanges).toBe(true);
    act(() => result.current.cancel());
    expect(result.current.editData.lines).toEqual(lines);
    expect([result.current.hasChanges, result.current.isEditing]).toEqual([false, true]);
  });

  it.each([
    ['the server says this person may not', { id: 24, status: 'active' }, false],
    ['it is journalized', { id: 25, status: 'active', dt_journaled: 1 }, true],
  ])('never opens for edit when %s', async (_why, record, may_edit) => {
    api.getRecord.mockResolvedValue({ record, may_edit });
    const { result } = renderHook(() => useRecordForm({ modelName: 'contact', recordId: record.id, layout: contactLayout, autoEdit: true }));
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.canEdit).toBe(false);
    act(() => result.current.startEdit());
    expect(result.current.isEditing).toBe(false);
  });

  it('will not open a closed record for edit', async () => {
    const { result } = await load('order', { id: 21, version: 1, status: 'complete', totals: {} }, orderLayout);
    expect(result.current.canEdit).toBe(false);
    act(() => result.current.startEdit());
    expect(result.current.isEditing).toBe(false);
  });

  it("shows the server's sentence when a save is refused and stays in edit", async () => {
    const { result } = await load('contact', { id: 8, version: 1, name_first: 'B', attention: 'B', status: 'active' }, contactLayout);
    api.saveRecord.mockRejectedValue({ response: { data: { message: "Not on the contact list yet: status 'bogus'." } } });
    act(() => result.current.startEdit());
    act(() => result.current.setField('status', 'bogus'));
    await act(() => result.current.save());
    expect(toasts[toasts.length - 1]).toEqual({ message: "Save failed: Not on the contact list yet: status 'bogus'.", type: 'error' });
    expect(result.current.isEditing).toBe(true);
  });

  it('shows a contact field from its communication cache', async () => {
    const { result } = await load('contact', { id: 9, version: 1, attention: 'C', phone_id: 5, status: 'active',
      refs: { links: { phone: [{ id: 5, number: '555-1212' }] } } }, contactLayout);
    expect(result.current.currentData.phone).toBe('555-1212');
  });
  // ── A document's date: admin or superuser, before journalizing (Bill, 2026-11-27) ──
  const invoiceHeader: any = { model: 'invoice', family: 'sell', sections: [{ type: 'header', columns: [] }] };

  it('sends a changed document date as epoch ms with its _unlock signal', async () => {
    const { result } = await load('invoice', { id: 30, version: 2, dt_created: 1_791_000_000_000, status: 'open' }, invoiceHeader);
    act(() => result.current.startEdit());
    act(() => result.current.setField('dt_created', '2026-10-01T04:59:59.999Z'));
    await act(() => result.current.save());
    expect(api.saveRecord).toHaveBeenCalledWith('invoice',
      { id: 30, version: 2, dt_created: Date.parse('2026-10-01T04:59:59.999Z'), _unlock: ['dt_created'] });
  });

  it('sends no _unlock when the document date did not change', async () => {
    const { result } = await load('invoice', { id: 31, version: 2, dt_created: 1_791_000_000_000, status: 'open' }, invoiceHeader);
    act(() => result.current.startEdit());
    act(() => result.current.setField('status', 'released'));
    await act(() => result.current.save());
    expect(api.saveRecord).toHaveBeenCalledWith('invoice', { id: 31, version: 2, status: 'released' });
  });

  it("shows the server's refusal of a journalized document's date as it comes", async () => {
    const { result } = await load('invoice', { id: 32, version: 2, dt_created: 1_791_000_000_000, status: 'open' }, invoiceHeader);
    api.saveRecord.mockRejectedValue({ response: { status: 409, data: { message: 'Unjournalize, change the date, journalize again.' } } });
    act(() => result.current.startEdit());
    act(() => result.current.setField('dt_created', '2026-10-01T04:59:59.999Z'));
    await act(() => result.current.save());
    expect(toasts[toasts.length - 1]).toEqual({ message: 'Save failed: Unjournalize, change the date, journalize again.', type: 'error' });
  });
});

describe('a cost typed on an item is asked why (Q908)', () => {
  const itemLayout: any = { model: 'item', family: 'products', sections: [{ type: 'header', columns: [] }] };
  const record = { id: 4, version: 2, name: 'Widget', cost: { standard: 3, last: 3.57, avg: 3.57 } };

  it('sends the reason with the save, saves without one when it is left blank, and saves nothing on Cancel', async () => {
    const ask = vi.spyOn(window, 'prompt');
    const { result } = await load('item', record, itemLayout);
    const type = (last: number) => { act(() => result.current.startEdit()); act(() => result.current.setField('cost', { ...record.cost, last })); };

    ask.mockReturnValueOnce('the vendor raised it');
    type(5.6);
    await act(() => result.current.save({ keepEditing: true }));
    expect(api.saveRecord).toHaveBeenLastCalledWith('item', { id: 4, version: 2, cost: { ...record.cost, last: 5.6 }, _reason: 'the vendor raised it' });

    ask.mockReturnValueOnce('');
    type(5.6);
    await act(() => result.current.save({ keepEditing: true }));
    expect(api.saveRecord).toHaveBeenLastCalledWith('item', { id: 4, version: 2, cost: { ...record.cost, last: 5.6 } });

    ask.mockReturnValueOnce(null);
    type(5.6);
    let took = true;
    await act(async () => { took = await result.current.save({ keepEditing: true }); });
    expect(took).toBe(false);
    expect(api.saveRecord).toHaveBeenCalledTimes(2);
    expect(result.current.isEditing).toBe(true);
    expect(result.current.editData.cost.last).toBe(5.6);

    ask.mockClear();
    act(() => result.current.setField('cost', record.cost));
    act(() => result.current.setField('name', 'Widget, large'));
    await act(() => result.current.save({ keepEditing: true }));
    expect(ask).not.toHaveBeenCalled();
    expect(api.saveRecord).toHaveBeenLastCalledWith('item', { id: 4, version: 2, name: 'Widget, large' });
    ask.mockRestore();
  });
});

describe('movedElsewhere', () => {
  const prev = { id: 1, version: 3, status: 'open', priority: 1, totals: { total: 5 }, lines: [{ id: 9 }], refs: {} };
  const record = { id: 1, version: 4, status: 'complete', priority: 2, totals: { total: 7 }, lines: [], refs: { a: 1 }, comments: { process: [1] } };
  it('takes what the server changed and keeps what the person is editing', () => {
    expect(movedElsewhere({ ...prev, priority: 8 }, record, ['priority'])).toEqual({
      ...prev, version: 4, status: 'complete', priority: 8, refs: { a: 1 }, comments: { process: [1] }, dt_modified: undefined });
  });
});

describe('a document journalized from its open form (browser pass m21, defect 6)', () => {
  const invoiceLayout: any = { ...orderLayout, model: 'invoice' };
  const WORDS = 'Invoice 1078-inv for 28.12 is journalized, so it is reversed, not ended. To reverse it: make a credit memo '
    + '(open the invoice and choose Workflow, Credit Memo: the same lines at negative quantities, at the prices it charged), and journalize that.';

  it('is read again as closed: editing ends, the new version is held, and the form has the words for how it is corrected', async () => {
    const { result } = await load('invoice', { id: 180, version: 10, status: 'released', dt_journaled: 0, lines: [] }, invoiceLayout);
    act(() => result.current.startEdit());
    expect(result.current.isEditing).toBe(true);
    expect(result.current.howReversed).toBeNull();

    // Workflow, Journalize answered; the form reads the record again (WorkflowSelect: reload).
    api.getRecord.mockResolvedValue({ record: { id: 180, version: 13, status: 'released', dt_journaled: 1798600000000, lines: [] },
      may_edit: true, how_reversed: WORDS });
    await act(() => result.current.fetchData());

    await waitFor(() => expect(result.current.isEditing).toBe(false));
    expect(result.current.editTier).toBe('closed');
    expect(result.current.canEdit).toBe(false);
    expect(result.current.data.version).toBe(13);          // not the 10 a Save would have sent: "modified by another user"
    expect(result.current.howReversed).toBe(WORDS);
  });

  it('a record that is not journalized has no such words', async () => {
    const { result } = await load('invoice', { id: 181, version: 1, status: 'planned', dt_journaled: 0, lines: [] }, invoiceLayout);
    expect(result.current.howReversed).toBeNull();
  });
});
