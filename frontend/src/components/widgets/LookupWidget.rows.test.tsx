// @vitest-environment jsdom
// What a found record is called. With byIda (the JSON page) and in the linked-records search a party is its company, not
// its contact person (click test 2027-01-01, G1). Every other lookup, as on an order or an item, reads as it did.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';

const { getRecord, getRecords } = vi.hoisted(() => ({ getRecord: vi.fn(), getRecords: vi.fn() }));
vi.mock('@/api/wcapi', () => ({ getRecord, getRecords, saveRecord: vi.fn(), createRecord: vi.fn(), refusedFrom: (e: Error) => e }));
vi.mock('@/hooks/useAddOrg', () => ({ ORGS: [], useAddOrg: () => () => undefined }));
vi.mock('@/context/PermissionsContext', () => { const access = { mayView: () => true, loading: false }; return { usePermissions: () => ({}), useMayView: () => access }; });
vi.mock('@/components/common/ValueLabel', () => ({ default: () => null }));

import { LookupWidget } from './LookupWidget';
import { RecordSearchInline } from '@/apps/common/components/panels/LinkedRecordsPanel';

const org = { id: 5620, ida: 'CUST-05', display_name: 'Harborview Supplies', company: 'Harborview Supplies', attention: 'Skyler Shaw', email: 'sky@h.test' };
const document = { id: 170, ida: '1082-so', attention: 'Skyler Shaw', company: { id: 5620, name: 'Harborview Supplies', attention: 'Skyler Shaw' } };
const contact = { id: 7, ida: 'C-7', display_name: 'Skyler Shaw', attention: 'Skyler Shaw', company: 'Harborview Supplies', email: 'sky@h.test' };
const item = { id: 9, ida: 'BB200', name: 'Ball bearing', description: 'steel' };

const answer = (record: object) => { getRecords.mockResolvedValue({ results: [record] }); getRecord.mockResolvedValue({ record }); };
const box = (model: string) => screen.getByPlaceholderText(new RegExp(`search ${model}`, 'i')) as HTMLInputElement;
const row = async () => (await waitFor(() => { const r = window.document.querySelector('.db-lookup-option'); expect(r).not.toBeNull(); return r!; })).textContent;
beforeEach(() => { getRecord.mockReset(); getRecords.mockReset(); });
afterEach(cleanup);

const named: [string, object, string][] = [
  ...['customer', 'vendor', 'manufacturer', 'rep', 'employee', 'other_org'].map((m): [string, object, string] => [m, org, 'CUST-05, Harborview Supplies']),
  ['customer', { ...org, attention: '' }, 'CUST-05, Harborview Supplies'],
  ...['order', 'invoice', 'quote', 'purchase', 'workorder', 'receipt'].map((m): [string, object, string] => [m, document, '1082-so, Harborview Supplies, Skyler Shaw']),
  ['order', { ...document, attention: 'Harborview Supplies' }, '1082-so, Harborview Supplies'],
  ['order', { ...document, company: {} }, '1082-so, Skyler Shaw'],
  ['cash', { ...document, attention: undefined }, '1082-so, Harborview Supplies'],
  ['contact', contact, 'C-7, Skyler Shaw'],
  ['item', item, 'BB200, Ball bearing'],
];

describe('a party is its company, a document its company and person, a contact the person', () => {
  it.each(named)('byIda: %s %#', async (model, record, text) => {
    answer(record);
    render(<LookupWidget name="record" model={model} value={record} byIda mayAdd={false} onChange={() => undefined} />);
    expect(box(model).value).toBe(text);
    fireEvent.change(box(model), { target: { value: 'har' } });
    expect(await row()).toBe(text);
  });
  it.each(named)('linked-records search: %s %#', async (model, record, text) => {
    answer(record);
    render(<RecordSearchInline linkedModel={model} excludeIds={new Set()} onSelect={() => undefined} onClose={() => undefined} />);
    fireEvent.change(box(model), { target: { value: 'har' } });
    const found = await waitFor(() => { const r = window.document.querySelector('.db-list-row'); expect(r).not.toBeNull(); return r!; });
    expect([...found.querySelectorAll('span')].map((s) => s.textContent).filter(Boolean).join(', ')).toBe(text);
  });
});

it('byIda: text typed and not picked gives way to the chosen record on leaving, and a pick still counts', async () => {
  answer(item);
  const onChange = vi.fn();
  render(<LookupWidget name="record" model="item" value={{ id: 1, ida: 'AA1', name: 'Axle' }} byIda onChange={onChange} />);
  fireEvent.focus(box('item'));
  fireEvent.change(box('item'), { target: { value: 'ball' } });
  await row();
  fireEvent.blur(box('item'));                                   // as the mouse goes down on a row
  expect(box('item').value).toBe('AA1, Axle');
  fireEvent.click(window.document.querySelector('.db-lookup-option')!);
  expect(onChange).toHaveBeenLastCalledWith(9);
  expect(box('item').value).toBe('BB200, Ball bearing');
});

describe('every other lookup is as it was before the JSON page', () => {
  it.each([
    ['customer', org, undefined, 'Harborview Supplies', 'Harborview Suppliessky@h.test'],
    ['contact', contact, undefined, 'Skyler Shaw', 'Skyler Shawsky@h.test'],
    ['contact', contact, 'attention', 'Skyler Shaw', 'Skyler Shawsky@h.test'],
    ['item', item, undefined, 'Ball bearing', 'Ball bearing'],
    ['item', item, 'ida', 'BB200', 'BB200'],
    ['order', document, undefined, 'Skyler Shaw', 'Skyler Shaw'],
  ])('%s, display %#', async (model, record, displayField, name, text) => {
    answer(record);
    const onChange = vi.fn();
    render(<LookupWidget name="x" model={model} value={record.id} displayField={displayField} onChange={onChange} />);
    await waitFor(() => expect(box(model).value).toBe(name));
    fireEvent.focus(box(model));
    expect(box(model).value).toBe(name);                         // the name stays to be typed in
    fireEvent.change(box(model), { target: { value: '170' } });
    expect(onChange).toHaveBeenLastCalledWith(null);             // the link clears until a pick
    expect(await row()).toBe(text);
    expect(getRecords.mock.calls).toEqual([[model, { keyword: '170', limit: 10 }]]);      // never asked for as an id
    expect(screen.getByText('+ Add "170"')).toBeTruthy();
    fireEvent.blur(box(model));
    expect(box(model).value).toBe('170');                        // what was typed stays
    fireEvent.click(window.document.querySelector('.db-lookup-option')!);
    expect(onChange).toHaveBeenLastCalledWith(record.id);
    expect(box(model).value).toBe(name);
  });
  it('one digit asks nothing', async () => {
    render(<LookupWidget name="x" model="item" value={null} onChange={() => undefined} />);
    fireEvent.change(box('item'), { target: { value: '7' } });
    await new Promise((r) => setTimeout(r, 300));
    expect(getRecords).not.toHaveBeenCalled();
  });
});
