/**
 * The next action, read from the record's refs, never by loading the Action (Bill, 2026-11-27:
 * "{id, action[1], assigned_to[1], dt_deadline}. The action should not load unless it is being
 * changed in a dialog. It is for display only in the .refs." — then "Add status").
 *
 * The server writes refs.links.action[] as these summaries, next action first
 * (backend apps/core/services/action_summary). This only reads and words entry [0].
 */
import { formatDt } from '@/utils/fieldFormatters';
import { SHIPPED_FORMATTING, type Formatting } from '@/utils/formatting';

/** The list column and the path the summaries live at. */
export const NEXT_ACTION_PATH = 'refs.links.action';

export interface ActionEntry {
  id: number;
  action?: string;
  assigned_to?: string;
  dt_deadline?: number;
  status?: string;
}

/** Entry [0] of the record's action links; null when it has none. */
export function nextActionOf(record: any): ActionEntry | null {
  const listed = record?.refs?.links?.action;
  return firstEntry(listed);
}

export function firstEntry(listed: unknown): ActionEntry | null {
  const first = Array.isArray(listed) ? listed[0] : null;
  return first && typeof first === 'object' && (first as ActionEntry).id != null ? (first as ActionEntry) : null;
}

/** "text — assignee — deadline (local date) — status", blanks left out; '' when none. */
export function nextActionText(entry: ActionEntry | null, fmt: Formatting = SHIPPED_FORMATTING): string {
  if (!entry) return '';
  const deadline = Number(entry.dt_deadline) > 0 ? formatDt(Number(entry.dt_deadline), 'date', 'dt_deadline', fmt) : '';
  return [entry.action, entry.assigned_to, deadline, entry.status].filter(Boolean).join(' — ');
}
