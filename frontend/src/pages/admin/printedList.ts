import { allListed, numId, type ListQuery } from '@/hooks/useDataBrowser';

export interface ListState {
  /** The page on screen, and how many records the list's query matches. */
  records: any[];
  totalRecords: number;
  listQuery: { current: ListQuery | null };
  selectedRowIds: Set<number>;
  subsetMode: 'all' | 'show' | 'omit';
}

export interface PrintedList {
  rows: any[];
  /** What the person chose that leaves records out, for the report's heading; '' when nothing does. */
  scope: string;
  /** The list is not searched or filtered, and no rows are picked from it: all there is, less `omit`. */
  whole: boolean;
  omit: number[];
}

/** Not filters: the page and the order. */
const PAGING = new Set(['limit', 'offset', 'ordering', 'sort', 'dir', 'view']);

const filtersOf = (query: ListQuery | null): string[] => Object.entries(query?.params ?? {})
  .filter(([key]) => !PAGING.has(key))
  .map(([key, value]) => (key === 'keyword' ? `search "${value}"` : key.replace(/^exclude__/, 'not ').split('__')[0]));

/** The one row whose document a report prints; an omitted row is not it. */
export function pickedOne({ records, selectedRowIds, subsetMode }: ListState): number | null {
  const picked = records.map((r) => numId(r.id)).filter((id) => id !== null && selectedRowIds.has(id));
  return subsetMode !== 'omit' && picked.length === 1 ? picked[0] : null;
}

/** What a list report prints: every record the list's search and filters match, on every page (Bill,
 *  2026-12-20: no artificial gaps, every record is covered), less the rows omitted, or only the rows
 *  picked when there are several or Show Selected is on. */
export async function readPrintedList(list: ListState): Promise<PrintedList> {
  const { records, totalRecords, listQuery, selectedRowIds, subsetMode } = list;
  const isPicked = (r: any) => selectedRowIds.has(numId(r.id) ?? -1);
  const all = records.length < totalRecords && listQuery.current ? await allListed(listQuery.current) : records;
  const picked = all.filter(isPicked);
  const filters = [...new Set(filtersOf(listQuery.current))];
  const said = filters.length ? [`filtered by ${filters.join(', ')}`] : [];

  if (subsetMode === 'omit' && picked.length) {
    return { rows: all.filter((r) => !isPicked(r)), scope: [...said, `${picked.length} omitted`].join(' · '),
      whole: !filters.length, omit: picked.map((r) => Number(r.id)) };
  }
  if (subsetMode === 'show' || picked.length > 1) {
    return { rows: picked, scope: [...said, 'only those picked'].join(' · '), whole: false, omit: [] };
  }
  return { rows: all, scope: said.join(''), whole: !filters.length, omit: [] };
}
