/** What a to_<model> command or a clone made (quote~to_order and the rest): the new document's model and id. The server saves the target with
 *  its lines (Bill, 2026-11-08: "save with lines"), so the host only opens it. Null for any
 *  other result. One reader for every host. */
export interface MadeDocument { model: string; id: number }

export function madeDocument(result: any): MadeDocument | null {
  if (!result) return null;
  // <any>~clone: the copy is what the person works on next, so it is opened as a converted document is. Left on
  // the source with "Clone completed.", they did not know a copy existed or its number (browser pass 2026-12-30, defect 15).
  if (result.clone_id && typeof result.model_name === 'string') return { model: result.model_name, id: Number(result.clone_id) };
  for (const model of ['order', 'invoice', 'purchase', 'receipt', 'workorder']) {
    const id = result[`${model}_id`];
    if (id) return { model, id: Number(id) };
  }
  return null;
}
