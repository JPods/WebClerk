/**
 * "Return to Bill of Materials" on items and "Reverse Workorder" on workorders (Report.config.action; Bill, Q843, Q846):
 * says how many first and asks for the quantity, then the server makes one open negative workorder for each.
 */
import { manageAction } from '@/api/wcapi';

interface Row { id: number; ida: string }
interface Answer { made: { message: string }[]; refused: { message: string }[] }

export const isReversalReport = (action: unknown): boolean => action === 'return_to_bom' || action === 'reverse_workorder';

/** The server makes this many in one request at most (backend reversal_reports.MOST). */
export const MOST = 50;

const workorders = (n: number): string => `${n} open negative workorder${n === 1 ? '' : 's'}`;

export const question = (action: string, rows: Row[]): string => action === 'return_to_bom'
  ? `Make ${workorders(rows.length)}, one for each item, with the parts of its bill of materials: ${rows.map((r) => r.ida).join(', ')}.`
    + ' Nothing moves until you check and complete them.\n\nHow many of each go back? '
    + (rows.length === 1 ? 'A number.' : 'One number for all, or one for each in this order.')
  : `Make ${workorders(rows.length)}, one for each selected workorder: ${rows.map((r) => r.ida).join(', ')}? Nothing moves until you check and complete them.`;

/** What was made and why another was not; '' when the person did not go on. */
export async function runReversalReport(action: string, rows: Row[]): Promise<string> {
  if (rows.length > MOST) return `Select at most ${MOST}; ${rows.length} are selected. Nothing was made.`;
  const params: Record<string, unknown> = { ids: rows.map((r) => r.id) };
  if (action === 'return_to_bom') {
    const said = window.prompt(question(action, rows))?.trim();
    if (!said) return '';
    params.quantity = said;
  } else if (!window.confirm(question(action, rows))) return '';
  try {
    const { made, refused } = await manageAction(action, params) as Answer;
    return [`${made.length} made and left open.`, ...made.map((r) => r.message),
      ...(refused.length ? [`${refused.length} not made:`, ...refused.map((r) => r.message)] : [])].join('\n');
  } catch (e: any) {
    const why = e?.response?.data?.message || e?.message || String(e);
    return e?.response ? `Nothing was made: ${why}` : `No answer came (${why}). Look at the workorders before running it again.`;
  }
}
