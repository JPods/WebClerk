import { numId } from '@/hooks/useDataBrowser';

interface ListState {
  records: any[];
  /** What Show Selected or Omit Selected leaves on screen; every record when neither is on. */
  displayRecords: any[];
  selectedRowIds: Set<number>;
  subsetMode: 'all' | 'show' | 'omit';
  totalRecords: number;
}

/** What a report run from the list prints: the rows Omit or Show leaves, else the rows picked when there
 *  are several, else the page. An omitted row never prints: neither in a list nor as the one picked. */
export function printedList({ records, displayRecords, selectedRowIds, subsetMode, totalRecords }: ListState) {
  const picked = records.filter((r) => selectedRowIds.has(numId(r.id) ?? -1));
  if (subsetMode === 'omit' && selectedRowIds.size) {
    return { rows: displayRecords, total: totalRecords - picked.length, oneId: null, isCut: true };
  }
  const oneId = picked.length === 1 ? numId(picked[0].id) : null;
  if (subsetMode === 'show') return { rows: displayRecords, total: displayRecords.length, oneId, isCut: true };
  if (picked.length > 1) return { rows: picked, total: picked.length, oneId, isCut: true };
  return { rows: records, total: totalRecords, oneId, isCut: false };
}
