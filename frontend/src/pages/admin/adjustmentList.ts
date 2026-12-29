/**
 * The Inventory Adjustment List report (Report.config.action inventory_adjustment_list; Bill, Q847): asks whether each
 * item's parts are listed too, then downloads the spreadsheet file the server wrote.
 */
import { manageAction } from '@/api/wcapi';
import { downloadText } from '@/utils/downloadText';

export const ADJUSTMENT_LIST = 'inventory_adjustment_list';

/** With parts (true), without (false), or not at all (null). */
export function askWithBom(): boolean | null {
  for (let words = ''; ; words = 'Please answer y or n. ') {
    const said = prompt(`${words}List each item's parts (BOM) beneath it? y or n`, 'n');
    if (said === null) return null;
    const answer = said.trim().toLowerCase();
    if (answer === 'y' || answer === 'yes') return true;
    if (answer === 'n' || answer === 'no') return false;
  }
}

/** Downloads the file; what to tell the person. */
export async function downloadAdjustmentList(ids: number[], withBom: boolean): Promise<string> {
  const made = await manageAction(ADJUSTMENT_LIST, { ids, with_bom: withBom }) as
    { content: string; filename: string; items: number; parts: number };
  downloadText(made.content, made.filename, 'text/csv');
  const left = ids.length - made.items;
  return `Downloaded ${made.filename}: ${made.items} item${made.items === 1 ? '' : 's'}`
    + (made.parts ? `, ${made.parts} part${made.parts === 1 ? '' : 's'}` : '')
    + (left ? `. ${left} left out: no stock is kept of ${left === 1 ? 'it' : 'them'}, or it is already listed` : '');
}
