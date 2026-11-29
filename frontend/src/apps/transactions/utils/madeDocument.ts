/** What a to_<model> command made (quote~to_order and the rest): the new document's model and id. The server saves the target with
 *  its lines (Bill, 2026-11-08: "save with lines"), so the host only opens it. Null for any
 *  other result. One reader for every host. */
export interface MadeDocument { model: string; id: number }

export function madeDocument(result: any): MadeDocument | null {
  if (!result) return null;
  for (const model of ['order', 'invoice', 'purchase', 'receipt', 'workorder']) {
    const id = result[`${model}_id`];
    if (id) return { model, id: Number(id) };
  }
  return null;
}
