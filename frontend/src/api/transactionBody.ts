/**
 * transactionBody — what a document save (order, invoice, quote, purchase, workorder) sends of
 * the fields it is handed: the read-only and calculated ones are the server's and never go.
 *
 * One function, used by the save itself (wcapi.saveTransactionWithLines) and by the size check
 * before it (useRecordForm.saveBody), so what is weighed is what is sent.
 */

/** Header fields a document save never sends. */
const HEADER_STRIP_KEYS = [
    'uuid', 'customer_config', 'customer_company',
    'totals', 'actions', 'refs', 'metadata',
    // finance stays: it carries the tax jurisdiction and rate the user chose.
    'sell', 'cost', 'flow',
    'prefs', 'commission', 'health_rating',
    'dt_created', 'dt_modified',
    'is_archived',
    // 'version' stays: the server refuses a stale save (412) only when it is sent (C2-04).
    'security_level',
];

/** Line fields a document save never sends. */
const LINE_STRIP_KEYS = [
    // 'tax' stays: a rate typed on a line is the user's input (recheck 2).
    // 'totals' is stripped: line results belong to the server's totals engine.
    // '_removed' is the local display flag and never goes over the wire;
    // '_delete' DOES — it is how the backend is told to delete that row.
    '_removed',
    'uuid', 'metadata', 'prefs',
    'physical', 'actions', 'totals',
    'dt_created', 'dt_modified', 'health_rating',
    'is_archived',
    'security_level',
];

export function transactionBody(payload: Record<string, any>): Record<string, any> {
  const body: Record<string, any> = Object.fromEntries(
    Object.entries(payload).filter(([k]) => !HEADER_STRIP_KEYS.includes(k)),
  );
  if (Array.isArray(body.lines)) {
    body.lines = body.lines.map((line: any) => Object.fromEntries(
      Object.entries(line).filter(([k]) => !LINE_STRIP_KEYS.includes(k)),
    ));
  }
  return body;
}
