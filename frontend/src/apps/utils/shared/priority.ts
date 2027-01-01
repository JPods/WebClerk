/**
 * priority — what an Action's or a Project's priority number reads as, in one place: 1 is the highest, 6 the lowest
 * (a Project's stop at 5, and its list is its own).
 * The labels are the model's own list (wc:model config.selectlists.priority); the colors, by number, are here. Kanban and
 * Gantt each had a map of their own from 1 "low" to 4 "critical", so "1 - Highest" showed as Low (live walk 2027-01-01).
 */
import { useMemo } from 'react';
import { useModelBehaviors } from '@/hooks/useModelBehaviors';
import { labelOfValue, selectOptionsOf, type SelectOption } from '@/utils/fieldBehaviorsOf';

/** The list as shipped, for a login that is not sent the model's definition (a vendor's or a manufacturer's). */
export const SHIPPED_PRIORITIES = [
  { value: 1, label: '1 - Highest' },
  { value: 2, label: '2 - High' },
  { value: 3, label: '3 - Medium' },
  { value: 4, label: '4 - Normal' },
  { value: 5, label: '5 - Low' },
  { value: 6, label: '6 - Lowest' },
];
const SHIPPED = selectOptionsOf({ type: 'select', options: SHIPPED_PRIORITIES })!;

/** What a new Action is given where the person has not chosen: 3, Medium. */
export const MEDIUM_PRIORITY = 3;

/** An Action's priority list. `ask` is false while there is nothing to show it for: the definition is not read then. */
export function usePriorityOptions(ask = true): SelectOption[] {
  const { priority } = useModelBehaviors(ask ? 'action' : '');
  return useMemo(() => selectOptionsOf(priority) ?? SHIPPED, [priority]);
}

export const priorityLabel = (options: SelectOption[], value: unknown): string => labelOfValue(options, value) || 'none';

/** The color a chart draws it in, which is print and SVG too, so hex. None, or a number not on the list, is gray. */
const COLORS: Record<number, string> = { 1: '#ef4444', 2: '#f97316', 3: '#f59e0b', 4: '#3b82f6', 5: '#93c5fd', 6: '#cbd5e1' };
export const priorityColor = (value: unknown): string => COLORS[Number(value)] ?? '#94a3b8';

/** The classes of its badge on a card, in the theme's colors. */
const MUTED = 'bg-[var(--db-badge-muted-bg)] text-[var(--db-badge-muted-text)]';
const TINTS: Record<number, string> = {
  1: 'bg-[var(--db-badge-red-bg)] text-[var(--db-badge-red-text)]',
  2: 'db-tint-orange',
  3: 'bg-[var(--db-badge-gold-bg)] text-[var(--db-badge-gold-text)]',
  4: 'bg-[var(--db-badge-blue-bg)] text-[var(--db-badge-blue-text)]',
  5: 'bg-[var(--db-badge-green-bg)] text-[var(--db-badge-green-text)]',
};
export const priorityTint = (value: unknown): string => TINTS[Number(value)] ?? MUTED;

/** How many of these have each priority: every entry of the list in its order, then any value that is not on it, so
 *  the counts add up to the whole. */
export function countByPriority(tasks: { priority?: number | null }[], options: SelectOption[]): { value: string; label: string; count: number }[] {
  const counts = new Map(options.map((o) => [o.value, 0]));
  for (const { priority } of tasks) {
    const key = priority == null ? '' : String(priority);
    counts.set(key, (counts.get(key) ?? 0) + 1);
  }
  return [...counts].map(([value, count]) => ({ value, label: priorityLabel(options, value), count }));
}
