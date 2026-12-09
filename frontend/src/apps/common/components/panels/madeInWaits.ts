/**
 * madeInWaits — why "+ add", assign, "+ link" and upload are inactive in a record's panels (Bill, 2026-12-09: "In a new
 * order, with no customer selected, I think the + add should be inactive until the customer
 * is selected").
 *
 * A preview of the door's answer, for speed of view. The door decides: `new` refuses a record
 * made in a document that has no customer or vendor (backend MADE_IN_NEEDS on the document
 * behaviours, core/services/new.py _born_in), and its refusal is what the user is told if this
 * list and that one ever differ.
 */
const DOCUMENTS = ['quote', 'order', 'invoice', 'purchase', 'receipt', 'workorder', 'requisition', 'cash'];
const PARTIES = ['customer', 'vendor'];

export function madeInWaits(parentModel: string, parent: Record<string, any> | null | undefined): string | null {
  if (!parent || !DOCUMENTS.includes(parentModel)) return null;
  const has = PARTIES.filter(n => n in parent || `${n}_id` in parent);
  if (!has.length || has.some(n => parent[n] || parent[`${n}_id`])) return null;
  return `Choose the ${has.join(' or ')} on this ${parentModel} and save; related records wait for it.`;
}
