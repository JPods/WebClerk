// @vitest-environment jsdom
// The strip under a document's lines, and the sum at the foot of a column.
import { describe, expect, it, vi } from 'vitest';
import { render } from '@testing-library/react';
import { Provider } from 'react-redux';
import { MemoryRouter } from 'react-router-dom';
import { configureStore } from '@reduxjs/toolkit';

// The reader may see and edit every field: what a role is held from has tests of its own.
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({ loading: false, canViewModel: () => true, canViewField: () => true, canEditField: () => true, viewRefusal: () => null }) }));
vi.mock('@/context/WindowManagerContext', () => ({ useWindowManager: () => ({ ensureWindow: () => {} }) }));
vi.mock('@/api/axios', () => ({ default: { get: async () => ({ data: { data: {} } }), post: async () => ({ data: { data: {} } }) }, authClient: {} }));

import LineCardRenderer from '../LineCardRenderer';
import DataGrid from '@/components/common/DataGrid';

const inApp = (page: React.ReactElement) => render(
  <Provider store={configureStore({ reducer: {
    auth: () => ({ user: { role: 'sales' } }), toast: () => ({}), company: () => ({ company: null, currency: {}, config: {} }) } })}>
    <MemoryRouter>{page}</MemoryRouter>
  </Provider>).container;

const line = (id: number, totals?: object) => ({ id, line_number: id, item: { ida_item: `A${id}` }, quantity: { active: 1, remaining: 0 }, price: { unit: 10 }, totals });
/** The strip as [label, value] pairs. */
const strip = (data: any) => {
  const spans = [...inApp(<LineCardRenderer section={{ type: 'line_card', family: 'sell' } as any} data={data} modelName="order"
    isEditing={false} isLocked onLinesChange={() => {}} />).querySelectorAll('span')].map((s) => s.textContent ?? '');
  return Object.fromEntries(['lines:', 'tax:', 'ship:', 'other:', 'total:'].map((l) => [l, spans[spans.lastIndexOf(l) + 1]]));
};

describe("a document's strip", () => {
  it('sums the lines and states each charge the server sent', () => {
    expect(strip({ lines: [line(1, { amount: 10 }), line(2, { amount: 5 })], totals: { tax: 1, shipping: 0, other: 2, total: 18 } }))
      .toEqual({ 'lines:': '$15.00', 'tax:': '$1.00', 'ship:': '$0.00', 'other:': '$2.00', 'total:': '$18.00' });
  });
  it('leaves blank what did not come, the sum of the lines with it', () => {
    expect(strip({ lines: [line(1, { amount: 10 }), line(2)], totals: {} }))
      .toEqual({ 'lines:': '', 'tax:': '', 'ship:': '', 'other:': '', 'total:': '' });
  });
});

describe('the foot of a grid column', () => {
  const foot = (records: any[]) => inApp(<DataGrid hideToolbar records={records} columns={['name', 'amount']}
    fieldBehaviors={{ amount: { type: 'currency' } } as any} />).querySelector('tfoot, [data-wc="dg-footer"], .dg-foot')?.textContent ?? '';
  it('is the sum of the rows', () => { expect(foot([{ id: 1, name: 'a', amount: 10 }, { id: 2, name: 'b', amount: 0 }])).toContain('10.00'); });
  it('is a true 0 when the rows say 0', () => { expect(foot([{ id: 1, name: 'a', amount: 0 }])).toContain('0.00'); });
  it('says nothing when no row has a value', () => { expect(foot([{ id: 1, name: 'a', amount: null }, { id: 2, name: 'b' }])).not.toMatch(/\d/); });
});

describe("a column's heading", () => {
  const heads = (props: object) => [...inApp(<DataGrid records={[{ id: 1, city: 'Tulsa', photo: 'x' }]} columns={['city', 'photo']} {...props} />)
    .querySelectorAll('thead tr:first-child th span')].map((s) => s.textContent);
  it('is the field name when a layout or a behavior gives an empty label', () => {
    expect(heads({ fieldBehaviors: { city: { label: '' } }, fieldSpecs: { photo: { label: '' } } })).toEqual(expect.arrayContaining(['city', 'photo']));
  });
  it('is empty only where the column itself says it has none', () => {
    const shown = heads({ richColumns: [{ name: 'city' }, { name: 'photo', heading: '' }] });
    expect(shown).toContain('city');
    expect(shown).not.toContain('photo');
  });
});
