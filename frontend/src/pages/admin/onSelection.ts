/**
 * One action on each selected row of a list (Delete Selected, Apply to Selection; scrub F4 and F5, 2026-12-29).
 *
 * Each row goes through its own request: a refusal on one stops nothing else. The answer says how many were done and
 * lists each refused record with the server's own sentence, in the toast a refused form save uses (an error toast
 * stays until closed). Before, a refusal went to the console and the person saw the same rows come back with no reason.
 */
import { refusalMessage } from '@/hooks/useRecordForm';

export interface Refused { label: string; why: string }
export interface SelectionAnswer { done: number; refused: Refused[] }
type Toast = { message: string; type: 'success' | 'error' };

/** A row's name for a person: its ida, else its id. */
export const labelsOf = (records: readonly any[] | undefined) => (id: number): string =>
  String((records || []).find((r) => Number(r?.id) === id)?.ida || `#${id}`);

/** "3 deleted." or "3 deleted, 2 not deleted:" and one line for each refused record. `about` leads it when the
 *  action has a value of its own ("status = void: 6 changed, 4 not changed:"). */
export function selectionToast(done: string, { done: count, refused }: SelectionAnswer, about = ''): Toast {
  const lead = about ? `${about}: ` : '';
  if (!refused.length) return { message: `${lead}${count} ${done}.`, type: 'success' };
  return { message: [`${lead}${count} ${done}, ${refused.length} not ${done}:`, ...refused.map((r) => `${r.label}: ${r.why}`)].join('\n'), type: 'error' };
}

/** Runs `work` on each id in turn and says what happened. `done` is the word for it: "deleted", "changed". */
export async function onSelection(ids: number[], labelOf: (id: number) => string, done: string,
                                  work: (id: number) => Promise<unknown>, say: (toast: Toast) => void, about = ''): Promise<SelectionAnswer> {
  const answer: SelectionAnswer = { done: 0, refused: [] };
  for (const id of ids) {
    try { await work(id); answer.done += 1; } catch (e) { answer.refused.push({ label: labelOf(id), why: refusalMessage(e) }); }
  }
  say(selectionToast(done, answer, about));
  return answer;
}
