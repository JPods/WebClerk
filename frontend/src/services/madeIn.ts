/**
 * madeIn — the one way the browser makes a record inside another, and the one answer to
 * whether related actions wait (Bill, 2026-12-09: "I think it would be good to have these
 * behavior in a centralized service").
 *
 * makeIn: a screen says only where it is. The door sets the new record's own field for the
 * parent, or lists each in the other's refs.links, copies what the parent holds, and refuses
 * with coaching when the parent lacks what is needed (backend core/services/new.py _born_in).
 * No screen names a link field or writes a link for a record it makes.
 *
 * madeInWaits: why "+ add", assign, "+ link" and upload are inactive in a record's panels
 * ("In a new order, with no customer selected, I think the + add should be inactive until the
 * customer is selected"). A preview of the door's answer, for speed of view: the door decides
 * (MADE_IN_NEEDS on the document behaviours), and its refusal is what the user is told if this
 * list and that one ever differ.
 */
import { deleteRecord, newRecord, saveRecord } from '@/api/wcapi';

/** Where a record is made. */
export interface ParentLink {
  /** The parent's model: the server chooses how the new record belongs to it (what a panel sends). */
  model?: string;
  /** The new record's field that links it to the parent (customer_id, contact_id). */
  field?: string;
  /** Or the parent's refs.links bucket, for a parent no field points at: 'action' (the server
   *  writes the Action and the units it services onto the new record). */
  link?: 'action';
  id: number;
}

/** Make a `model` record in `parent`; `values` are what the user typed, saved as its next save.
 *  When the door refuses the values, the empty record just made is deleted and the refusal is
 *  what the caller gets: a refused entry leaves nothing behind (six blank phones on one contact
 *  from six refused tries; Bill, 2026-12-11). */
export async function makeIn(model: string, parent: ParentLink | null | undefined, values: Record<string, unknown> = {}) {
  const made = await newRecord(model, parent ? { _parent: parent } : {});
  if (Object.keys(values).length) {
    try {
      await saveRecord(model, { ...values, id: made.id });
    } catch (refused) {
      await deleteRecord(model, made.id).catch(() => undefined);
      throw refused;
    }
  }
  return made;
}

const DOCUMENTS = ['quote', 'order', 'invoice', 'purchase', 'receipt', 'workorder', 'requisition', 'cash'];
const PARTIES = ['customer', 'vendor'];

export function madeInWaits(parentModel: string, parent: Record<string, any> | null | undefined): string | null {
  if (!parent || !DOCUMENTS.includes(parentModel)) return null;
  const has = PARTIES.filter(n => n in parent || `${n}_id` in parent);
  if (!has.length || has.some(n => parent[n] || parent[`${n}_id`])) return null;
  return `Choose the ${has.join(' or ')} on this ${parentModel} and save; related records wait for it.`;
}
