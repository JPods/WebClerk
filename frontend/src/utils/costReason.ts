/**
 * Why a cost on an item was changed by hand (Bill, 2026-12-31, Q908: "the users will have a justification for by
 * hand changes"). The server keeps the change's record whatever is sent: a process comment on the item and an audit
 * log entry, with the reason when one came as `_reason` (a signal, not a field). The reason is asked for and never
 * required. This only decides whether to ask; what counts as a change is the server's to say.
 */

/** Under `cost`, what no person types: the average is the stock's, and the rest are no figure. */
const NOT_TYPED = new Set(['avg', 'log', 'history', 'currency']);

const empty = (v: unknown) => v === null || v === undefined || v === '' || Number(v) === 0;
const same = (a: unknown, b: unknown) => (empty(a) && empty(b)) || (!empty(a) && !empty(b) && Number(a) === Number(b)) || a === b;
const said = (v: unknown) => (empty(v) ? 'nothing' : String(v));

/** Each cost figure that differs, in words: "cost.last 3.57 → 5.6". */
export function costFiguresChanged(loaded: unknown, edited: unknown, path = 'cost'): string[] {
  const was = (loaded && typeof loaded === 'object' && !Array.isArray(loaded) ? loaded : {}) as Record<string, unknown>;
  const now = (edited && typeof edited === 'object' && !Array.isArray(edited) ? edited : {}) as Record<string, unknown>;
  const out: string[] = [];
  for (const key of [...new Set([...Object.keys(was), ...Object.keys(now)])].sort()) {
    if (path === 'cost' && NOT_TYPED.has(key)) continue;
    const [a, b] = [was[key], now[key]];
    if (Array.isArray(a) || Array.isArray(b)) continue;
    const inner = [a, b].some((v) => v !== null && typeof v === 'object');
    if (inner) out.push(...costFiguresChanged(a, b, `${path}.${key}`));
    else if (!same(a, b)) out.push(`${path}.${key} ${said(a)} → ${said(b)}`);
  }
  return out;
}

/**
 * The save body of an item, with the reason the person gave when a cost figure in it changed. Null when they chose
 * Cancel: nothing is saved and the edit stays. A blank answer saves without a reason.
 */
export function withCostReason(
  modelName: string, loaded: Record<string, unknown> | null | undefined, body: Record<string, unknown>,
  ask: (words: string) => string | null | undefined = (words) => window.prompt(words),
): Record<string, unknown> | null {
  if (modelName !== 'item' || !('cost' in body)) return body;
  const changed = costFiguresChanged(loaded?.cost, body.cost);
  if (!changed.length) return body;
  const answer = ask(`You changed ${changed.join(', ')}. Why? Your reason is kept with the change, in the item's process `
    + 'comments and in the audit log. Leave it blank to save without a reason. Cancel goes back to the item without saving.');
  if (answer === null) return null;
  const reason = typeof answer === 'string' ? answer.trim() : '';
  return reason ? { ...body, _reason: reason } : body;
}
