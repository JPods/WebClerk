/**
 * One action on each selected row of a list (Delete Selected, Apply to Selection; scrub F4 and F5, 2026-12-29).
 *
 * Each row goes through its own request: a refusal on one stops nothing else. The answer says how many were done and
 * lists each refused record with the server's own sentence, in the toast a refused form save uses (an error toast
 * stays until closed). Before, a refusal went to the console and the person saw the same rows come back with no reason.
 */
import { refusalMessage } from '@/hooks/useRecordForm';

export interface Refused { label: string; why: string }
/** `already`: the rows the action found done before it came (an item already published): counted apart, never as done. */
export interface SelectionAnswer { done: number; refused: Refused[]; already?: number }
type Toast = { message: string; type: 'success' | 'error' };

/** A row's name for a person: its ida, else its id. */
export const labelsOf = (records: readonly any[] | undefined) => (id: number): string =>
  String((records || []).find((r) => Number(r?.id) === id)?.ida || `#${id}`);

/** "3 deleted." or "3 deleted, 2 not deleted:" and one line for each refused record. `about` leads it when the
 *  action has a value of its own ("status = void: 6 changed, 4 not changed:"). Rows found already done are said apart,
 *  as the record's own Workflow says it: "1 published, 1 already published: nothing was changed on it." */
export function selectionToast(done: string, { done: count, refused, already = 0 }: SelectionAnswer, about = ''): Toast {
  const lead = about ? `${about}: ` : '';
  const counts = [
    ...(count || !already ? [`${count} ${done}`] : []),
    ...(already ? [`${already} already ${done}`] : []),
    ...(refused.length ? [`${refused.length} not ${done}`] : []),
  ].join(', ');
  if (refused.length) return { message: [`${lead}${counts}:`, ...refused.map((r) => `${r.label}: ${r.why}`)].join('\n'), type: 'error' };
  return { message: already ? `${lead}${counts}: nothing was changed on ${already === 1 ? 'it' : 'them'}.` : `${lead}${counts}.`, type: 'success' };
}

/** Runs `work` on each id in turn and says what happened. `done` is the word for it: "deleted", "changed".
 *  `wasAlready` reads a row's answer: true when the server found it done before and changed nothing. */
export async function onSelection(ids: number[], labelOf: (id: number) => string, done: string,
                                  work: (id: number) => Promise<unknown>, say: (toast: Toast) => void, about = '',
                                  wasAlready?: (result: unknown) => boolean): Promise<SelectionAnswer> {
  const answer: SelectionAnswer = { done: 0, refused: [] };
  for (const id of ids) {
    try {
      const result = await work(id);
      if (wasAlready?.(result)) answer.already = (answer.already || 0) + 1; else answer.done += 1;
    } catch (e) { answer.refused.push({ label: labelOf(id), why: refusalMessage(e) }); }
  }
  say(selectionToast(done, answer, about));
  return answer;
}
