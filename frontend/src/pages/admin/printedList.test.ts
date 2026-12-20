import { describe, expect, it } from 'vitest';
import { printedList } from './printedList';

const rows = [1, 2, 3, 4].map((id) => ({ id }));
const ids = (list: any[]) => list.map((r) => r.id);
const list = (subsetMode: 'all' | 'show' | 'omit', picked: number[], records = rows, totalRecords = records.length) => {
  const has = (r: any) => picked.includes(r.id);
  const displayRecords = subsetMode === 'all' ? records : records.filter((r) => has(r) === (subsetMode === 'show'));
  const got = printedList({ records, displayRecords, selectedRowIds: new Set(picked), subsetMode, totalRecords });
  return { ...got, rows: ids(got.rows) };
};

describe('what a report run from the list prints', () => {
  it('omitted rows never print, one omitted or several', () => {
    expect(list('omit', [2])).toEqual({ rows: [1, 3, 4], total: 3, oneId: null, isCut: true });
    expect(list('omit', [2, 3])).toEqual({ rows: [1, 4], total: 2, oneId: null, isCut: true });
    expect(list('omit', [1, 2, 3, 4]).rows).toEqual([]);
  });
  it('nor from a filtered list, where a row picked before may not be on it', () => {
    const filtered = rows.slice(1, 3);
    expect(list('omit', [2], filtered)).toMatchObject({ rows: [3], total: 1 });
    expect(list('omit', [1], filtered)).toMatchObject({ rows: [2, 3], total: 2, isCut: true });
  });
  it('a long list counts what it leaves out', () => {
    expect(list('omit', [2], rows, 90)).toMatchObject({ rows: [1, 3, 4], total: 89 });
  });
  it('rows picked or shown print; one row clicked is a document, and a list is the page', () => {
    expect(list('all', [2, 3])).toEqual({ rows: [2, 3], total: 2, oneId: null, isCut: true });
    expect(list('show', [2])).toEqual({ rows: [2], total: 1, oneId: 2, isCut: true });
    expect(list('all', [2])).toEqual({ rows: [1, 2, 3, 4], total: 4, oneId: 2, isCut: false });
    expect(list('omit', [])).toEqual({ rows: [1, 2, 3, 4], total: 4, oneId: null, isCut: false });
  });
});
