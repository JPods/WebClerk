/** A cash's amount as money moved: its amount is always positive and its type is the direction, so money
 *  paid out shows as minus wherever a list mixes both. */
export const signedCash = (r: { amount?: unknown; type?: unknown; [field: string]: unknown }): number =>
  Number(r.amount ?? 0) * (r.type === 'cash-out' ? -1 : 1);
