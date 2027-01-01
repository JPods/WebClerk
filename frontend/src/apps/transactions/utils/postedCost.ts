/** A journalized invoice's cost and margin from the ledger, served with the record as posted_cost
 *  (backend accounts/services/posted_cost.py; Bill, 2027-01-01, Q918). Null before it is journalized, and for a
 *  role that does not view cost and margin. The screen shows these figures; it works none of them out. */
export interface PostedCost {
  /** All three null when the lines hold a cost and the ledger holds none for it: not known, so drawn blank. */
  cost: number | null;
  margin: number | null;
  margin_pc: number | null;
  /** False while a receipt that brought goods this invoice had already shipped is not journalized. */
  complete: boolean;
  /** By line id; null when the ledger's cost cannot be told by line. */
  lines: Record<string, { cost: number; margin: number }> | null;
}

/** Which cost the panel shows; nothing for the lines' own, as before journalizing. "none posted" where the ledger
 *  holds no cost: blank when the lines had one (null), $0.00 when nothing is what it cost. */
export const costNote = (posted?: PostedCost | null): string | undefined =>
  !posted ? undefined : posted.cost === null ? 'none posted' : !posted.complete ? 'posted so far'
    : posted.cost === 0 ? 'none posted' : 'posted';
