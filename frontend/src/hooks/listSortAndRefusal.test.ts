import { describe, expect, it } from 'vitest';
import { errMsg, filterableColumns, sortableColumns } from './useDataBrowser';

describe('sortableColumns', () => {
  it('offers a sort on a table column, a link by either name, and nothing else', () => {
    const columns = sortableColumns([
      { name: 'ida', type: 'CharField' },
      { name: 'customer', type: 'ForeignKey' },
      { name: 'totals', type: 'JSONField' },
      { name: 'margin', type: 'Calculated', calculated: { formula: 'a - b' } },
    ]);
    expect([...columns].sort()).toEqual(['customer', 'customer_id', 'ida']);
    expect(columns.has('totals.total')).toBe(false);
  });
  it('offers none when the model named no fields', () => {
    expect(sortableColumns(undefined).size).toBe(0);
  });
});

describe('filterableColumns', () => {
  const fields = [
    { name: 'ida', type: 'CharField' },
    { name: 'company', type: 'CharField' },
    { name: 'customer', type: 'ForeignKey' },
    { name: 'totals', type: 'JSONField' },
    { name: 'margin', type: 'Calculated', calculated: { formula: 'a - b' } },
  ];
  it('offers a filter under a table column, a link by either name, and a leaf inside a column', () => {
    const can = filterableColumns(fields, {});
    expect(['ida', 'customer', 'customer_id', 'totals.total', 'totals.lines[0].amount'].map(can)).toEqual([true, true, true, true, true]);
  });
  it('offers one under a computed value the model filters on a column, and under no other', () => {
    // Browser pass 2026-12-26, defect 7: the box under display_name answered 400 on five party lists.
    const can = filterableColumns(fields, { display_name: 'company' });
    expect(can('display_name')).toBe(true);
    expect(['address_full', 'phone', 'margin'].map(can)).toEqual([false, false, false]);
    expect(filterableColumns(fields, undefined)('display_name')).toBe(false);
  });
});

describe('errMsg', () => {
  it("shows the door's sentence for a refused list, not the transport's", () => {
    const refused = Object.assign(new Error('Request failed with status code 400'), {
      response: { status: 400, data: { success: false, message: "order: cannot filter on 'terms': your role may not view it.",
        error: { code: 'field_not_viewable', details: { model_name: 'order', fields: ['terms'] } } } },
    });
    expect(errMsg(refused, 'Failed to load records')).toContain("cannot filter on 'terms'");
  });
  it('keeps a plain error as it is', () => {
    expect(errMsg(new Error('offline'), 'Failed')).toBe('offline');
  });
});
