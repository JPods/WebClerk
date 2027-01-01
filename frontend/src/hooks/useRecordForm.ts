/**
 * useRecordForm — one record on a form: read, edit, save through the door (plan 101, step 2).
 *
 * The common parent Bill asked for (2026-11-01) is this hook, not a component: it holds what
 * ModelDetailPage and TransactionDetail each held on their own — the record and its edit copy,
 * the edit tier from the layout's edit_rules and the journal, the edit hold, the draft a list
 * hands over, changed-fields save (lines included, identified by `_delete`), the refused-save
 * sentence, the totals the browser computes while editing (readme 107), the communication cards a
 * contact's phone and address are edited in, the window-channel refresh, and the host contract
 * DataBrowser's inline pane uses. db.form draws on it; db.detail (step 5) will too.
 *
 * What is a transaction here is read from the layout, not a model list: a layout with a
 * line_card section has lines, totals and a party. Picking the party saves the pick at once and
 * reloads: the server fills the header from the org (readme 106 rule 3, party_fill.py).
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useDispatch } from 'react-redux';
import { getRecord, RecordNotFound, saveRecord, saveTransactionWithLines } from '@/api/wcapi';
import { transactionBody } from '@/api/transactionBody';
import { showToast } from '@/store/slices/toastSlice';
import { useAddRecord } from '@/hooks/useAddRecord';
import { useEditHold, type HeldBy } from '@/hooks/useEditHold';
import { useWindowInFront } from '@/context/WindowInFrontContext';
import type { DetailLayout } from '@/hooks/useDetailLayout';
import { useFormDraft, type DraftGetter } from '@/hooks/useFormDraft';
import { changedFields } from '@/utils/changedFields';
import { withCostReason } from '@/utils/costReason';
import { withDocumentDateUnlock } from '@/utils/documentDate';
import { contactsToSend } from '@/apps/transactions/components/panels/LineContactsPanel';
import { applyDerived } from '@/utils/derivedFields';
import { checkJsonLimits, describeJsonLimitProblems, jsonLimitsLoaded, loadJsonLimits } from '@/utils/jsonLimits';
import { COMMUNICATION_FIELDS, communicationField, communicationValue, showsCommunication } from '@/utils/communicationFields';
import { windowChannel } from '@/utils/windowChannel';
import { partyOf } from '@/apps/transactions/components/detail/CustomerSearch';
import { getActiveLines, getRemovedLines, isPersistedLine } from '@/apps/transactions/services/lineItemService';
import { applyFieldUpdate, lineColumnFor } from '@/apps/transactions/utils/lineFields';
import { computeTotals, settlementOf, type LineTotals } from '@/apps/transactions/services/totalsCompute';
import { onReopened, recordPage, takeClosedDraft } from '@/hooks/closedDrafts';
import { useWindowPath } from '@/context/WindowPathContext';
import type { TransactionLine } from '@/apps/transactions/types/transactionTypes';

/** Keys the screen shows but the document does not store; never sent on save. */
export const DISPLAY_ONLY_KEYS = ['customer_config', 'customer_company', 'parent_summary', 'posted_cost', 'calc_context'] as const;

/** What the browser reports of its preview at save; the server says if what it saved differs
 *  (browser_totals.check_preview). */
const PREVIEW_REPORT_KEYS = ['amount', 'tax', 'shipping', 'other', 'total'] as const;

/** Of a line's refs the form writes only the people it names (readme 110): the links, the
 *  source and the keywords are the server's, and an echo of them is refused or would replace
 *  them. A line whose contacts did not change sends no refs. */
export function lineRefsToSend(body: Record<string, any>, loaded?: Record<string, any>): Record<string, any> {
  if (!body.refs || typeof body.refs !== 'object') return body;
  const { refs, ...rest } = body;
  const now = contactsToSend(refs.contacts);
  const before = contactsToSend(loaded?.refs?.contacts);
  return JSON.stringify(now) === JSON.stringify(before) ? rest : { ...rest, refs: { contacts: now } };
}

/**
 * The body a save sends, built once: `save` sends it and the size check weighs it, so the
 * check never refuses for what does not go (it weighed the whole `lines` array, and no line
 * edit could be saved on a document of seven lines or more; 2026-12-27).
 *
 *   body      — what is handed to the save (saveTransactionWithLines when lines go, else saveRecord)
 *   sent      — what of it reaches the server: a document save strips the server's own fields
 *   withLines — a touched or removed line goes with the header
 */
export function saveBody(modelName: string, data: Record<string, any> | null | undefined, editData: Record<string, any>,
                         previewTotals?: Record<string, any>): { body: Record<string, any>; sent: Record<string, any>; withLines: boolean } {
  // A removed line that was never saved simply disappears. A removed line that exists
  // in the database STAYS in the payload, identified with `_delete: true`, so the
  // backend deletes that row inside the same save as the header. Only its id goes with it:
  // the rest of the line is checked field by field, and refused every removal (2026-12-19).
  const allLines: TransactionLine[] = editData.lines || [];
  const deletions = getRemovedLines(allLines).filter(isPersistedLine)
    .map((l: TransactionLine) => ({ id: l.id, _delete: true }));
  const dirtyLines = getActiveLines(allLines).filter((l: any) => l._dirty || l._new);
  // Only what changed goes: the header fields that differ from the record as loaded and
  // the lines the person touched. The door accepts the fields the role's enumeration
  // names and refuses the rest, so echoing the whole record back refused every save
  // with lines from 2026-09-20 to 2026-10-25 (wc3).
  const editedHeader: Record<string, any> = { ...editData };
  for (const k of ["lines", ...DISPLAY_ONLY_KEYS]) delete editedHeader[k];
  const loadedById = new Map<number, any>((data?.lines || []).map((l: any) => [l.id, l]));
  const linesToSend = dirtyLines.map((l: any) => lineRefsToSend(isPersistedLine(l)
    ? { ...changedFields(loadedById.get(l.id), l), _dirty: true }
    : withoutEmpties(l), loadedById.get(l.id)));
  // A changed document date carries its unlock signal (admin or superuser; the server decides).
  const header: Record<string, any> = withDocumentDateUnlock(modelName, changedFields(data, editedHeader));
  // The version the edits were made on. Those an Undo put back may be older than the record as read again, and the
  // server then refuses them (412) instead of writing over the save made between.
  if (editData.version != null) header.version = editData.version;
  // The figures the person saw: the server compares them with what it saved and says so.
  // Not on the party pick: its save reprices the lines, so the figures change by right.
  if (previewTotals) header._totals_preview = Object.fromEntries(PREVIEW_REPORT_KEYS.map((k) => [k, previewTotals[k]]));
  const withLines = linesToSend.length > 0 || deletions.length > 0;
  const body = withLines ? { ...header, lines: [...linesToSend, ...deletions] } : header;
  return { body, sent: withLines ? transactionBody(body) : body, withLines };
}

/** Orgs whose primary contact's name, email, phone and address they show (PrimaryContactCard). */
export const ORGS_WITH_CONTACTS = ['customer', 'vendor', 'manufacturer', 'rep'];

export type EditTier = 'open' | 'pend' | 'closed';

export interface SaveOptions {
  keepEditing?: boolean; message?: string; report?: boolean;
  /** Told why, when the save is not taken. */
  onRefused?: (why: string) => void;
}

export interface RecordFormActions {
  /** True when the server took the edit. */
  save?: (opts?: SaveOptions) => Promise<boolean>;
  /** Saves what is typed and not saved, before a command works from the stored record; true when nothing is left unsaved. */
  saveEdits?: () => Promise<boolean>;
  /** Reads the record again, after a command that rewrote it. */
  refresh?: () => void;
  /** Put a value in a field, named by its path (`terms`, `lines[0].quantity.active`), as the
   *  form itself does; the person sees it, unsaved. Returns why it could not, or null. */
  enter?: (path: string, value: unknown) => string | null;
  /** The server's may_edit for the record on screen; absent until it is read. */
  mayEdit?: boolean;
  /** The number of the record on screen, for a host that names it; absent until it is read. */
  ida?: string;
  cancel?: () => void;
  addNew?: () => void;
  delete?: () => void;
}

export interface RecordFormOptions {
  modelName: string;
  recordId: number;
  layout: DetailLayout | null;
  /** The person's config.ui.detail.auto_edit (contactUI personUI): open straight into edit. */
  autoEdit?: boolean;
  /** In a list: hand over unsaved edits before the list moves on; take them back on Undo. */
  draft?: Record<string, any> | null;
  onDraftTaken?: () => void;
  onRegisterDraft?: (get: DraftGetter) => void;
  /** The host's toolbar (DataBrowser inline pane) takes the form's actions. */
  onRegisterActions?: (actions: RecordFormActions) => void;
  onEditStateChange?: (editing: boolean) => void;
  onAfterSave?: () => void;
}

/** A new line without the empty envelopes it was built with: `{}`, `[]` and `''` say
 *  nothing about a line that does not exist yet, and each is a path to refuse. */
export function withoutEmpties(value: any): any {
  if (Array.isArray(value)) return value.map(withoutEmpties);
  if (value === null || typeof value !== 'object') return value;
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(value)) {
    const kept = withoutEmpties(v);
    if (kept === '' || kept === null || kept === undefined) continue;
    if (Array.isArray(kept) && kept.length === 0) continue;
    if (typeof kept === 'object' && !Array.isArray(kept) && Object.keys(kept).length === 0) continue;
    out[k] = kept;
  }
  return out;
}

/** `prev` with `field` set, a dotted field written into its envelope (config.ship_to.company). */
export function nestedWrite(prev: any, field: string, value: unknown): any {
  if (!prev) return prev;
  if (!field.includes('.')) return { ...prev, [field]: value };
  const parts = field.split('.');
  const clone = JSON.parse(JSON.stringify(prev));
  let obj = clone;
  for (let i = 0; i < parts.length - 1; i++) {
    if (obj[parts[i]] == null || typeof obj[parts[i]] !== 'object') obj[parts[i]] = {};
    obj = obj[parts[i]];
  }
  obj[parts[parts.length - 1]] = value;
  return clone;
}

/** What the save repriced, in a sentence: the server's structured detail (readme 106 rule 5,
 *  transactions/services/reprice.py) — "2 lines repriced to wholesale, 1 kept". */
export function repriceNote(messages: unknown): string {
  const detail = (Array.isArray(messages) ? messages : []).find((m: any) => m && typeof m === 'object' && Array.isArray(m.repriced)) as any;
  if (!detail) return '';
  const n = detail.repriced.length;
  const kept = Array.isArray(detail.kept) ? detail.kept.length : 0;
  const parts = [];
  if (n) parts.push(`${n} line${n === 1 ? '' : 's'} repriced to ${detail.price_level || 'the new level'}`);
  if (kept) parts.push(`${kept} kept`);
  return parts.join(', ');
}

/** What the server said of a save it took, in its own sentences: a field it did not save, and why. */
export function saidOfSave(messages: unknown): string[] {
  return (Array.isArray(messages) ? messages : []).filter((m: unknown): m is string => typeof m === 'string' && !!m);
}

/** What a taken save tells the person: that it was saved, what was repriced, and what the server said of it. */
export function savedMessage(modelName: string, messages: unknown, message?: string): string {
  return [message || `${modelName} saved`, repriceNote(messages), ...saidOfSave(messages)].filter(Boolean).join('. ');
}

/** The server's sentence for a refused save, else the error's. */
export function refusalMessage(err: any): string {
  const resp = err?.response?.data;
  const raw = resp?.message || resp?.detail || resp?.error?.details || err?.message || String(err);
  const detail = Array.isArray(raw) ? raw.join('; ') : raw;
  return typeof detail === 'string' ? detail : JSON.stringify(detail);
}

/** The tier the layout's rules and the journal give a record: closed, pend (journalized,
 *  changes pend) or open. */
export function editTierOf(data: any, layout: DetailLayout | null): EditTier {
  if (!data || !layout) return 'closed';
  if (data.dt_journaled) return 'closed';
  const rules = (layout.edit_rules || {}) as any;
  const status = String(data[rules.status_field || 'status'] || '').toLowerCase();
  if (rules.closed_statuses?.includes(status)) return 'closed';
  if (rules.pend_statuses?.includes(status)) return 'pend';
  if (rules.open_statuses?.includes(status)) return 'open';
  if (rules.locked_statuses?.includes(status)) return 'closed';
  return 'open';
}

export function hasLineCard(layout: DetailLayout | null): boolean {
  return !!layout?.sections?.some((s: any) => s.type === 'line_card');
}

/** A held record after the server's copy moved: its plain values, refs and comments are taken,
 *  except the fields named in `edited`. Lines and figures wait for a full read, as before. */
export function movedElsewhere(prev: any, record: any, edited: string[] = []): any {
  const taken = Object.entries(record).filter(([k, v]) => !edited.includes(k)
    && (v === null || typeof v !== 'object' || k === 'comments'));
  return { ...prev, ...Object.fromEntries(taken), refs: record.refs, version: record.version, dt_modified: record.dt_modified };
}

export function useRecordForm(opts: RecordFormOptions) {
  const { modelName, recordId, layout, autoEdit, draft, onDraftTaken, onRegisterDraft,
          onRegisterActions, onEditStateChange, onAfterSave } = opts;
  const dispatch = useDispatch();
  const withLines = hasLineCard(layout);

  // ── Record state ─────────────────────────────────────────────────
  const [data, setData] = useState<any>(null);
  const [mayEdit, setMayEdit] = useState(false);      // the server's answer, read with the record
  // The record this login may edit, once it has been read and the server has said so: the one an edit hold is asked
  // for. Not read yet, not shown to this login, or read-only for its role, no hold is asked: each was a request the
  // server refused (403 edit_not_permitted for a rep's read-only project or invoice, 404 for an address it is not
  // shown; browser walks 2026-12-30 and 31, defect 26).
  const [editable, setEditable] = useState<number | null>(null);
  const [locked, setLocked] = useState<string[]>([]);      // the fields the record's own state locks: the server's list
  // How a journalized document is corrected, in the server's words (reversal.how_reversed); null for any other record.
  const [howReversed, setHowReversed] = useState<string | null>(null);
  // Why there is no record to show, when the server says: it is there and not yet this person's to open.
  const [notFoundWhy, setNotFoundWhy] = useState<string | null>(null);
  const [mayChecklist, setMayChecklist] = useState(false);      // and its answer for a checklist on it
  const [editData, setEditData] = useState<any>(null);
  const [isEditing, setIsEditing] = useState(false);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  // Undo after a close opens the record's own page and hands it the edits (closedDrafts). Only that page takes them, not
  // a form beside a list.
  const windowPath = useWindowPath();
  const ownPage = !!recordId && windowPath?.split('?')[0] === recordPage(modelName, recordId);
  const [reopened, setReopened] = useState(() => (ownPage ? takeClosedDraft(modelName, recordId) : null));
  useEffect(() => (ownPage ? onReopened(modelName, recordId, setReopened) : undefined), [ownPage, modelName, recordId]);
  const draftTaken = useCallback(() => { setReopened(null); onDraftTaken?.(); }, [onDraftTaken]);
  useFormDraft({ recordId, data, editData, setEditData, setIsEditing, draft: draft ?? reopened, onDraftTaken: draftTaken, onRegisterDraft });

  // ── Fetch ────────────────────────────────────────────────────────
  const fetchData = useCallback(async () => {
    if (!recordId) return;
    setLoading(true);
    try {
      const response = await getRecord(modelName, recordId);
      const record = (response as any)?.record || response;
      // The party's credit figures and name are shown beside the document, never stored on it.
      const party = partyOf(modelName);
      const custId = withLines ? (record?.[`${party}_id`] || record?.[party]) : null;
      if (custId) {
        try {
          const custResp = await getRecord(party, custId);
          const cust = (custResp as any)?.record || custResp;
          if (cust?.config) record.customer_config = cust.config;
          record.customer_company = cust?.company || cust?.display_name || cust?.name || '';
        } catch { /* customer not found */ }
      }
      // An org shows its primary contact (PrimaryContactCard reads it from the record).
      const contactId = ORGS_WITH_CONTACTS.includes(modelName) ? (record?.contact_id || record?.contact) : null;
      if (contactId) {
        try {
          const ctResp = await getRecord('contact', contactId);
          const ct = (ctResp as any)?.record || ctResp;
          if (ct) record._contact = ct;
        } catch { /* contact not found */ }
      }
      setMayEdit((response as any)?.may_edit === true);
      setEditable((response as { may_edit?: boolean } | null)?.may_edit === true ? recordId : null);
      setMayChecklist((response as any)?.may_checklist === true);
      setLocked((response as any)?.locked ?? []);
      setHowReversed((response as any)?.how_reversed || null);
      setNotFoundWhy(null);
      setData(record);
      setEditData({ ...record });
    } catch (err) {
      // Not found is shown in the page ("Record not found"); a toast is for a read that failed.
      if (!(err instanceof RecordNotFound)) {
        dispatch(showToast({ message: `Failed to load ${modelName}`, type: 'error' }));
      }
      setNotFoundWhy(err instanceof RecordNotFound ? err.why || null : null);
      setEditable(null);
      setData(null);
      setEditData(null);
    } finally {
      setLoading(false);
    }
  }, [modelName, recordId, withLines, dispatch]);

  useEffect(() => { fetchData(); }, [fetchData]);

  // ── Edit tier, hold, auto-edit ───────────────────────────────────
  const editTier = useMemo(() => editTierOf(data, layout), [data, layout]);
  // The hold is the person's while they are in the record: its window in front, or edits in it not yet saved.
  // Gone to another page with nothing unsaved, they have left it, and it is given back; back in front, it is taken again.
  const inFront = useWindowInFront();
  const [unsaved, setUnsaved] = useState(false);
  const hold = useEditHold(modelName, recordId || undefined, (inFront || unsaved) && editable === recordId);
  // While they were away it was not theirs, and another person may have saved it: back in front, it is read again.
  const wasAway = useRef(false);
  useEffect(() => {
    if (inFront && wasAway.current) fetchData();
    wasAway.current = !(inFront || unsaved);
  }, [inFront, unsaved]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (isEditing) hold.touch(); }, [editData]); // eslint-disable-line react-hooks/exhaustive-deps
  const canEdit = mayEdit && editTier !== 'closed' && !hold.heldBy;

  const startEdit = useCallback(() => {
    if (!canEdit || !data) return;
    setEditData((prev: any) => prev ?? { ...data });
    setIsEditing(true);
  }, [canEdit, data]);
  // Discard: the unsaved edits go and the record as read is shown, in the state it opened in: still in edit for a
  // person whose forms open so (autoEdit). Discard left every field grey for them (live test 2027-01-01).
  const cancel = useCallback(() => { setEditData(data); setIsEditing(!!autoEdit && canEdit); }, [data, autoEdit, canEdit]);

  // A record that closed while its form was open (journalized from Workflow, and read again) is no longer being
  // edited: Save would send the version and the fields of the record as it was.
  useEffect(() => { if (isEditing && data && editTier === 'closed') setIsEditing(false); }, [isEditing, data, editTier]);

  useEffect(() => {
    if (autoEdit && canEdit && data && !isEditing) {
      setEditData((prev: any) => prev ?? { ...data });          // what an Undo just put back is kept
      setIsEditing(true);
    }
  }, [autoEdit, canEdit, data]); // eslint-disable-line react-hooks/exhaustive-deps

  // ── Field and line changes ───────────────────────────────────────
  const setField = useCallback((field: string, value: unknown) => {
    setEditData((prev: any) => {
      if (!prev) return prev;
      const next = nestedWrite(prev, field, value);
      return field.includes('.') ? next : applyDerived(modelName, prev, next, field);
    });
    // A document's party is saved the moment it is picked: the server fills terms, level, the
    // bill-to and ship-to blocks and tax from the org, and the form reloads what it returns
    // (readme 106 rule 3; Bill, 2026-11-07: "the quote reloads with that customer's values").
    const party = partyOf(modelName);
    if (withLines && (field === party || field === `${party}_id`) && Number(value) > 0) {
      partyPicked.current = field;
    }
  }, [modelName, withLines]);
  const partyPicked = useRef<string | null>(null);

  // A pick of who a party block is taken from rides the save as a signal; the server fills the
  // block and the form reloads what it returns (Bill, 2026-11-11 and 12-10; party_fill.py).
  const partyFromPicked = useRef(false);
  const pickPartyFrom = useCallback((role: string, model: 'contact' | 'customer', id: number) => {
    partyFromPicked.current = true;
    setEditData((prev: any) => (prev ? { ...prev, _party_from: { role, model, id } } : prev));
  }, []);

  // Every line, removed ones included — they stay on screen marked deleted until the save.
  // If a child hands back a filtered array, the removed lines are merged back in, or the
  // `_delete` identification is lost and the rows would silently survive the save.
  const setLines = useCallback((lines: TransactionLine[]) => {
    setEditData((prev: any) => {
      if (!prev) return prev;
      const key = (l: TransactionLine) => `${l.id ?? ''}|${l.line_number ?? ''}`;
      const incoming = new Set(lines.map(key));
      const stillRemoved = getRemovedLines(prev.lines || []).filter((r: TransactionLine) => !incoming.has(key(r)));
      return { ...prev, lines: [...lines, ...stillRemoved] };
    });
  }, []);

  const enter = useCallback((path: string, value: unknown): string | null => {
    if (!canEdit || !editData) return `This ${modelName} cannot be changed.`;
    const named = /^lines\[(\d+)\]\.(.+)$/.exec(path);
    if (!named) { setIsEditing(true); setField(path, value); return null; }
    const index = Number(named[1]);
    const lines: any[] = editData.lines || [];
    const column = lineColumnFor(modelName, named[2]);
    if (!column || !lines[index]) return `This ${modelName} has no ${path}.`;
    setIsEditing(true);
    setLines(lines.map((l, i) => (i === index ? applyFieldUpdate(l, column, value) : l)));
    return null;
  }, [canEdit, editData, modelName, setField, setLines]);

  // ── Totals while editing: the browser's engine on the unsaved values (readme 107) ──
  // Display only: the computed totals never enter editData, so the save never sends totals.
  // It sends `_totals_preview`, and the server says if what it saved differs. The engine is
  // compute_totals' mirror, held to it by the pytest-written fixture; what it cannot read from
  // the document comes with the record as calc_context, and the settlement figures are the
  // loaded record's (journal facts, not arithmetic).
  const computed = useMemo((): { preview: { totals: Record<string, any>; byLine: Map<any, LineTotals | null> } | null; error: string | null } => {
    if (!withLines || !isEditing || !editData || !('totals' in editData)) return { preview: null, error: null };
    const active = getActiveLines(editData.lines || []);
    try {
      const out = computeTotals(editData, active, modelName,
                                { ...(editData.calc_context || {}), settlement: settlementOf(data, modelName) });
      return { preview: { totals: out.totals, byLine: new Map(active.map((l, i) => [l, out.lineTotals[i]])) }, error: null };
    } catch (err: any) {
      return { preview: null, error: err?.message || 'Totals could not be calculated' };
    }
  }, [withLines, isEditing, editData, data, modelName]);
  const preview = computed.preview;
  const previewError = computed.error;

  // ── Unsaved edits: what a close or a reload would lose ──
  const hasChanges = useMemo(() => {
    if (!isEditing || !editData) return false;
    const header: Record<string, any> = { ...editData };
    for (const k of ["lines", ...DISPLAY_ONLY_KEYS]) delete header[k];
    if (Object.keys(changedFields(data, header)).some((k) => k !== 'id' && k !== 'version')) return true;
    return (editData.lines || []).some((l: any) => l._dirty || l._new || (l._removed && isPersistedLine(l)));
  }, [isEditing, editData, data]);
  useEffect(() => { setUnsaved(hasChanges); }, [hasChanges]);
  useEffect(() => {
    if (!hasChanges) return;
    const warn = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = ''; };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [hasChanges]);


  // ── Save: only what changed, lines identified ───────────────────
  // Save is off, with the reason beside it, while the edit would break a size limit.
  const [limitsReady, setLimitsReady] = useState(!!jsonLimitsLoaded());
  useEffect(() => { loadJsonLimits().then((l) => setLimitsReady(!!l)); }, []);
  const saveBlocked = useMemo(() => {
    if (!limitsReady || !isEditing || !editData) return undefined;
    const problems = checkJsonLimits(modelName, saveBody(modelName, data, editData).sent, editData);
    return problems.length ? describeJsonLimitProblems(problems) : undefined;
  }, [limitsReady, isEditing, editData, data, modelName]);

  /** Saves the edit; true when the server took it (a command that must follow a save asks). */
  const save = useCallback(async (opts?: SaveOptions): Promise<boolean> => {
    if (!editData || saveBlocked) { opts?.onRefused?.(saveBlocked || 'The record is not loaded.'); return false; }
    setSaving(true);
    try {
      const { body: built, withLines: sendsLines } = saveBody(modelName, data, editData,
        preview && opts?.report !== false ? preview.totals : undefined);
      // A cost typed on an item is asked why, once; the reason goes with the save and is never required (Q908).
      const body = withCostReason(modelName, data, built);
      if (body === null) return false;
      const saved = sendsLines ? await saveTransactionWithLines(modelName, body) : await saveRecord(modelName, body);
      dispatch(showToast({ message: savedMessage(modelName, saved?.messages, opts?.message), type: 'success' }));
      if (opts?.keepEditing !== true) setIsEditing(false);
      await fetchData();   // saving stays on until the saved record is on the screen
      onAfterSave?.();
      return true;
    } catch (err: any) {
      dispatch(showToast({ message: `Save failed: ${refusalMessage(err)}`, type: 'error' }));
      opts?.onRefused?.(refusalMessage(err));
      return false;
    } finally {
      setSaving(false);
    }
  }, [editData, data, saveBlocked, modelName, dispatch, fetchData, onAfterSave, preview]);

  // A command works from the stored record, so what is typed is saved before it, and it does not run when that save is
  // not taken. To Invoice and To Receipt made the document from the stored figures (live test 2027-01-01).
  const saveEdits = useCallback(async (): Promise<boolean> => {
    if (!hasChanges) return true;
    if (saveBlocked) dispatch(showToast({ message: `Not saved: ${saveBlocked}`, type: 'error' }));
    return save({ keepEditing: true });
  }, [hasChanges, save, saveBlocked, dispatch]);

  // A pick is saved by itself, so a refused one is put back as the record has it; other unsaved edits stay. Left on
  // the form, it showed the new customer's number over the old one's name, and every later save sent it and was
  // refused again (live test 2026-12-31).
  const savePick = useCallback(async (field: string, message: string) => {
    if (await save({ keepEditing: true, report: false, message })) return;
    setEditData((prev: any) => {
      if (!prev) return prev;
      const back = { ...prev };
      if (data && field in data) back[field] = data[field]; else delete back[field];
      return back;
    });
  }, [save, data]);

  // The party pick is on the edit copy now: save it and stay in edit on the reloaded record.
  useEffect(() => {
    if (!partyPicked.current || !editData) return;
    const field = partyPicked.current;
    partyPicked.current = null;
    savePick(field, `${partyOf(modelName) === 'vendor' ? 'Vendor' : 'Customer'} applied`);
  }, [editData, savePick, modelName]);

  useEffect(() => {
    if (!partyFromPicked.current || !editData?._party_from) return;
    partyFromPicked.current = false;
    savePick('_party_from', `${String(editData._party_from.role).replace('_', '-')} applied`);
  }, [editData, savePick]);

  const addRecord = useAddRecord();
  const addNew = useCallback(() => addRecord(modelName), [addRecord, modelName]);

  // ── Communications: a phone, address or domain is edited in its own record's card ──
  const [commCard, setCommCard] = useState<{ field: string; anchor: DOMRect } | null>(null);
  const openCommunication = useCallback((field: string, el: HTMLElement) => {
    if (communicationField(modelName, field)) setCommCard({ field, anchor: el.getBoundingClientRect() });
  }, [modelName]);
  const closeCommunication = useCallback(() => setCommCard(null), []);
  // A card save saves this record on the server too: take what changed — cache, pointers,
  // login email, version — and keep unsaved edits here.
  const refreshCommunications = useCallback(async () => {
    if (!recordId) return;
    const response = await getRecord(modelName, recordId);
    const record = (response as any)?.record || response;
    const pointers = Object.values(COMMUNICATION_FIELDS[modelName] || {}).map((c) => c.pointer);
    const pick = (prev: any) => prev && ({
      ...prev, refs: record.refs, ...Object.fromEntries(pointers.map((p) => [p, record[p]])),
      email: record.email, version: record.version, dt_modified: record.dt_modified,
    });
    setData(pick);
    setEditData(pick);
  }, [modelName, recordId]);
  // When a card in another window saves, show the server's refreshed cache (unless mid-edit).
  useEffect(() => windowChannel.on('record-saved', ({ model }: any) => {
    if (model && showsCommunication(modelName, model) && !isEditing) fetchData();
  }), [modelName, isEditing, fetchData]);

  // A save elsewhere can write this record's side of a link on the server, which moves its
  // version (reciprocal_links), or finish it (a signoff completes its action). Take what moved;
  // unsaved edits stay.
  const heldVersion = useRef<number | undefined>(undefined);
  heldVersion.current = data?.version;
  const held = useRef({ data, editData });
  held.current = { data, editData };
  useEffect(() => windowChannel.on('record-saved', async () => {
    if (!recordId || heldVersion.current === undefined) return;
    try {
      const response = await getRecord(modelName, recordId);
      const record = (response as any)?.record || response;
      if (!record || record.version === heldVersion.current) return;
      const { data: was, editData: edit } = held.current;
      if (edit && edit.version !== was?.version) return;     // edits an Undo put back, made on an older version: the save is to be refused
      setData((prev: any) => prev && movedElsewhere(prev, record));
      setEditData((prev: any) => prev && movedElsewhere(prev, record, was && edit ? Object.keys(changedFields(was, edit)) : []));
    } catch { /* the next save reports it */ }
  }), [modelName, recordId]);

  /** What the form shows: the edit copy while editing, with the communication cache entries
   *  the pointers name, and the server's preview totals on the document and its lines. */
  const currentData = useMemo(() => {
    const withCache = (rec: any) => rec && COMMUNICATION_FIELDS[modelName] ? {
      ...rec,
      ...Object.fromEntries(Object.entries(COMMUNICATION_FIELDS[modelName]).map(([f, c]) => [f, communicationValue(c, rec)])),
    } : rec;
    if (!isEditing) return withCache(data);
    if (!editData || !preview) return withCache(editData);
    return {
      ...withCache(editData),
      totals: preview.totals,
      lines: (editData.lines || []).map((l: any) => {
        const t = preview.byLine.get(l);
        return t ? { ...l, totals: t } : l;
      }),
    };
  }, [isEditing, data, editData, preview, modelName]);

  // ── Host contract (DataBrowser's inline pane owns the toolbar) ───
  // Registered while mounted, forgotten on unmount: an earlier record's save must not stay in
  // the host's ref after the pane moves on (the inventory of 2026-11-05 found it could).
  useEffect(() => {
    onRegisterActions?.({ save, saveEdits, refresh: fetchData, cancel, addNew, enter, ...(data ? { mayEdit, ida: data.ida } : {}) });
    return () => { onRegisterActions?.({}); };
  }, [onRegisterActions, save, saveEdits, fetchData, cancel, addNew, enter, data, mayEdit]);
  useEffect(() => { onEditStateChange?.(isEditing); }, [isEditing, onEditStateChange]);

  return {
    data, editData, currentData, isEditing, loading, saving, saveBlocked, hasChanges,
    editTier, canEdit, mayEdit, mayChecklist, locked, howReversed, notFoundWhy, isPendMode: editTier === 'pend', hold: hold.heldBy as HeldBy | null, forgetHold: hold.forget,
    withLines, preview, previewError,
    fetchData, startEdit, cancel, setField, setLines, pickPartyFrom, save, saveEdits, addNew, setData, setEditData,
    comm: { card: commCard, spec: commCard && communicationField(modelName, commCard.field),
            open: openCommunication, close: closeCommunication, refresh: refreshCommunications },
  };
}
