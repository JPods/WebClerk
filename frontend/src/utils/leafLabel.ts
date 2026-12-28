/**
 * What staff screens call a nested field when nothing labels it: its leaf's own name, or its branch's when the
 * leaf only holds the value (Bill, 2026-12-28, Q804: "if possible .bill_to, the number label adds not value. The
 * shape of the data communicates it is a phone number"). phones.bill_to.number is bill_to; totals.tax is tax.
 * The server's own guess says the same (apps/core/services/field_leaves.py leaf_label).
 */
const VALUE_LEAVES = new Set(['number', 'value', 'text', 'en']);

/** The branch's name when the leaf is a bare value; null when the leaf's own name says something. */
export function branchLabel(field: string): string | null {
  const parts = field.split('.');
  return parts.length > 1 && VALUE_LEAVES.has(parts[parts.length - 1]) ? bare(parts[parts.length - 2]) : null;
}

export function leafLabel(field: string): string {
  return branchLabel(field) ?? bare(field.split('.').pop() || field);
}

const bare = (name: string) => name.replace(/\[\d+\]$/, '');
