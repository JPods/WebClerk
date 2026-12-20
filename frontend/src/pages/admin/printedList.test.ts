import { beforeEach, describe, expect, it, vi } from 'vitest';

const getRecords = vi.fn();
vi.mock('@/api/wcapi', async (real) => ({ ...(await real() as object), getRecords: (...a: any[]) => getRecords(...a) }));
import { pickedOne, readPrintedList, type ListState } from './printedList';

// 2,300 customers: 46 pages on screen, three reads for a report. A search matches every 10th.
const EVERYONE = Array.from({ length: 2300 }, (_, i) => ({ id: i + 1 }));
const matching = (params: any) => EVERYONE.filter((r) => !params.keyword || r.id % 10 === 0);
const list = (params: object, over: Partial<ListState> = {}): ListState => ({
  records: matching(params).slice(0, 50), totalRecords: matching(params).length, selectedRowIds: new Set(), subsetMode: 'all',
  listQuery: { current: { model: 'customer', isView: false, params: { limit: 50, offset: 0, ordering: 'ida', ...params } } }, ...over });
const SEARCH = { keyword: 'acme' };

describe('a list report covers every record its list does (Bill, 2026-12-20)', () => {
  beforeEach(() => { getRecords.mockReset().mockImplementation(async (_model: string, p: any) => {
    const found = matching(p);
    return { results: found.slice(p.offset, p.offset + Math.min(p.limit, 1000)), total: found.length };
  }); });

  it('every page, not the one on screen, in the list\'s order', async () => {
    expect(await readPrintedList(list({}))).toEqual({ rows: EVERYONE, scope: '', whole: true, omit: [] });
    expect(getRecords.mock.calls.map(([, p]) => [p.offset, p.ordering])).toEqual([[0, 'ida'], [1000, 'ida'], [2000, 'ida']]);
  });
  it('a searched list is every match, and the heading says it is searched', async () => {
    const got = await readPrintedList(list(SEARCH));
    expect([got.rows.length, got.scope, got.whole]).toEqual([230, 'filtered by search "acme"', false]);
  });
  it('omitting leaves out only the rows omitted, whatever page they are on', async () => {
    const got = await readPrintedList(list({}, { subsetMode: 'omit', selectedRowIds: new Set([2, 1500]) }));
    expect([got.rows.length, got.scope, got.whole, got.omit]).toEqual([2298, '2 omitted', true, [2, 1500]]);
    expect(got.rows.some((r) => r.id === 2 || r.id === 1500)).toBe(false);
  });
  it('omitting from a searched list does not count a row the search left out', async () => {
    const got = await readPrintedList(list(SEARCH, { subsetMode: 'omit', selectedRowIds: new Set([3, 20]) }));
    expect([got.rows.length, got.scope, got.whole]).toEqual([229, 'filtered by search "acme" · 1 omitted', false]);
  });
  it('rows picked on two pages both print, and one clicked row picks no list', async () => {
    const got = await readPrintedList(list({}, { selectedRowIds: new Set([2, 1500]) }));
    expect([got.rows, got.scope, got.whole]).toEqual([[{ id: 2 }, { id: 1500 }], 'only those picked', false]);
    expect((await readPrintedList(list({}, { selectedRowIds: new Set([2]) }))).rows).toHaveLength(2300);
  });
  it('a list that fits its page is not read again', async () => {
    await readPrintedList(list({}, { records: EVERYONE.slice(0, 3), totalRecords: 3 }));
    expect(getRecords).not.toHaveBeenCalled();
  });
  it('a short read is an error, not a shorter report', async () => {
    getRecords.mockResolvedValue({ results: EVERYONE.slice(0, 5), total: 60 });
    await expect(readPrintedList(list({}))).rejects.toThrow("read 5 of the list's 60 records");
  });
  it('an omitted row is not the one whose document prints', () => {
    const one = { selectedRowIds: new Set([2]) };
    expect([pickedOne(list({}, one)), pickedOne(list({}, { ...one, subsetMode: 'omit' }))]).toEqual([2, null]);
  });
});
