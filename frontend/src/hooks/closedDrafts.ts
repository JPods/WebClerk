/**
 * closedDrafts — the way an Undo puts unsaved edits back on a record's own page.
 *
 * Bill, 2026-11-08 (readme 107): closing a window with unsaved edits is not refused (guide,
 * not barriers); a toast offers Undo. The edits are kept by that offer alone: when it is gone they are
 * gone. They were kept here from the close on, and came back by themselves the next time the
 * record's page opened, after a Cancel too (live test 2027-01-01). Undo opens the page and hands it the
 * edits through here; useRecordForm takes them. Nothing persists past the browser page: a reload
 * prompts (beforeunload) instead.
 */
type Edits = Record<string, any>;

// Handed over by an Undo, for the page it is opening.
const handedOver = new Map<string, Edits>();
// The record pages open now, which take them at once.
const pages = new Map<string, (edits: Edits) => void>();

/** The address of a record's own page. */
export const recordPage = (model: string, id: number) => `/${model}/${id}`;

/** Undo: the record's own page comes to the front with these edits on it. */
export function reopenWithEdits(ensureWindow: (path: string, title: string) => void, model: string, id: number, edits: Edits, label: string): void {
  const page = recordPage(model, id);
  const open = pages.get(page);
  if (open) open(edits); else handedOver.set(page, edits);
  ensureWindow(page, label);
}

/** The edits handed to this page, removed as they are taken; null when there are none. */
export function takeClosedDraft(model: string, id: number): Edits | null {
  const page = recordPage(model, id);
  const edits = handedOver.get(page) ?? null;
  handedOver.delete(page);
  return edits;
}

/** Sign-out: edits handed over and not yet taken go with the person who typed them. */
export function forgetClosedDrafts(): void {
  handedOver.clear();
}

/** A record's page that is open takes an Undo's edits itself. Returns the way to stop. */
export function onReopened(model: string, id: number, take: (edits: Edits) => void): () => void {
  const page = recordPage(model, id);
  pages.set(page, take);
  return () => { if (pages.get(page) === take) pages.delete(page); };
}
