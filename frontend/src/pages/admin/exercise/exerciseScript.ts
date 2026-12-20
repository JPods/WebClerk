/**
 * exerciseScript — what an exercise says (a wc:console Setting, kind 'exercise'; its shape is
 * checked by backend apps/core/services/exercise.py) and the plain parts of doing it: finding
 * the field, typing in it, and reading what changed. ExerciseRunner is the screen.
 */
import { toLocalInput } from '@/components/clock/clock';

export interface ExerciseAct {
  /** The field, by its path in the model (`data-field-path`). */
  point?: string;
  /** Or the button, by its `data-wc`. */
  button?: string;
  enter?: unknown;
}
export interface Expectation { of: string; field: string; change: number | 'up' | 'down' }
export interface ExerciseStep extends ExerciseAct {
  title: string;
  instruction: string;
  explanation?: string;
  /** The panel the target is in, opened first when it is closed (`data-wc-panel`). */
  panel?: string;
  then?: ExerciseAct[];
  expect?: Expectation[];
  show?: 'journal_preview';
  /** The ida of the Report to preview. */
  print?: string;
}
export interface Exercise { id: number; ida: string; label: string; description: string; sequence: number; steps: ExerciseStep[] }

export interface NamedRecord { model: string; id: number; ida: string }
export interface Started { made: NamedRecord; named: Record<string, NamedRecord>; kept: KeptRecord[] }
export interface KeptRecord extends NamedRecord { reason: string }
export interface Finished { deleted: NamedRecord[]; kept: KeptRecord[] }

export const settingToExercise = (rec: any): Exercise => ({
  id: rec.id, ida: rec.ida, label: rec.name, description: rec.config?.description || '',
  sequence: Number(rec.config?.sequence) || 0, steps: rec.config?.steps || [],
});

/** The one element an act names, inside the exercise's form; an Error naming it when there is
 *  none or more than one. It never moves on to something else. */
export function findTarget(form: Element, act: ExerciseAct): HTMLElement {
  const [attribute, name] = act.button ? ['data-wc', act.button] : ['data-field-path', act.point];
  const found = [...form.querySelectorAll<HTMLElement>(`[${attribute}]`)].filter((el) => el.getAttribute(attribute) === name);
  if (found.length === 1) return found[0];
  throw new Error(found.length ? `${name} is on this form ${found.length} times, so the exercise cannot point at it.`
    : `${name} is not on this form, so the exercise cannot point at it.`);
}

/** The value an act enters. `{minutes_ago}` is a moment, to the quarter hour. */
export function valueOf(enter: unknown, now: number): unknown {
  const ago = enter && typeof enter === 'object' ? (enter as { minutes_ago?: number }).minutes_ago : undefined;
  if (ago === undefined) return enter;
  const quarter = 15 * 60000;
  return toLocalInput(Math.floor(now / quarter) * quarter - ago * 60000);
}

/** Type in an input as a person does: React hears the change. */
export function typeInto(input: HTMLInputElement, value: unknown): void {
  const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set;
  set?.call(input, String(value));
  input.dispatchEvent(new Event('input', { bubbles: true }));
  if (input.value !== String(value)) throw new Error(`The field did not take ${String(value)}.`);
}

/** A figure on a record by its path; a list counts as how many it holds. */
export function figureAt(record: any, path: string): number {
  const at = path.split('.').reduce((o: any, k) => o?.[k], record);
  return Array.isArray(at) ? at.length : Number(at ?? 0);
}

export interface Reading extends Expectation { was: number; is: number }

export const isMet = (r: Reading): boolean => {
  const moved = r.is - r.was;
  if (r.change === 'up') return moved > 0.004;
  if (r.change === 'down') return moved < -0.004;
  return Math.abs(moved - r.change) < 0.005;
};

/** How a change is said: up 2, down 2, or only up. */
export const saysChange = (change: Expectation['change'], show: (n: number) => string = String): string =>
  typeof change === 'string' ? change : change === 0 ? 'no change' : `${change > 0 ? 'up' : 'down'} ${show(Math.abs(change))}`;
