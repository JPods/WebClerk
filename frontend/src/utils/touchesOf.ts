/**
 * Which touches are a record's own: the touch's own field that names it. A touch names its contact
 * (contact_id), the Action it came from (action_id) and its org (org_model, org_id); the touch dialog writes
 * them, and the server fills the org from the contact. One reading for the count on the touch badge and for
 * the rows of a record's TOUCHES panel: the badge counted by these fields while the panel listed only the
 * parent's refs.links.touch, so a logged touch raised the count and was in no list (browser pass m29,
 * defect 39). Null: no field of a touch names a record of this model.
 */
const ORGS = ['customer', 'vendor', 'manufacturer', 'rep', 'employee'];

export function touchesOf(model: string, id: number): Record<string, unknown> | null {
  if (model === 'contact') return { contact_id: id };
  if (model === 'action') return { action_id: id };
  if (ORGS.includes(model)) return { org_id: id, org_model: model };
  return null;
}
