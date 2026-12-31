/* LastChecked: 2026-08-26 | WhereUsed: DynamicDetail (universal panel) | WhoCreated: Bill+Claude */
/**
 * LinkedRecordsPanel — universal panel for linking any model to any record.
 *
 * Links are stored in refs.links.{modelName} on the parent record.
 * Built on DbColumns for consistent column config, hamburger, section header.
 *
 * Usage:
 *   <LinkedRecordsPanel
 *     linkedModel="item"
 *     parentModel="action"
 *     parentId={42}
 *   />
 *
 * Or the rows are the records whose own field names the parent (byField: a serial's item_id,
 * a BOM line's parent_item_id) — the field is the link and the parent stores nothing. Every
 * panel list is this code (Bill, 2026-10-31: "all panels and lists have the same inherited
 * code and only very rare specialty behaviors"); a panel's speciality comes in as props.
 *
 * The panel:
 *   1. Reads refs.links.{linkedModel} from parent record → [{id: N}, ...]; for touches, also the
 *      touches whose own field names the parent (utils/touchesOf)
 *   2. Fetches those records via getRecords
 *   3. Displays in DbColumns with standard columns (ida, name, status)
 *   4. "+ add" opens inline search → pick record → appends to refs.links
 *   5. "×" removes from refs.links
 *   6. Hamburger for column order/visibility
 *   7. Collapsed by default
 */
import ValueLabel from '@/components/common/ValueLabel';
import { fieldBehaviorsOf } from '@/utils/fieldBehaviorsOf';
import { windowChannel } from '@/utils/windowChannel';
import { showsCommunication } from '@/utils/communicationFields';
import { touchesOf } from '@/utils/touchesOf';
import React, { useState, useEffect, useCallback, useMemo, useRef } from "react";
import { usePanelAdd, usePanelOpen } from "@/hooks/usePanelAdd";
import { madeInWaits } from '@/services/madeIn';
import { useWindowManager } from "@/context/WindowManagerContext";
import { usePermissions } from "@/context/PermissionsContext";
import { useDispatch } from "react-redux";
import { getRecord, getRecords, saveRecord, createRecord } from "@/api/wcapi";
import { usePanelRecords } from "@/hooks/usePanelRecords";
import { showToast } from "@/store/slices/toastSlice";
import { DbColumns } from "./DbColumns";
import type { DbColumnDef } from "./DbColumns";
import { getModelDetailPath, getModelWindowTitle, getModelWindowPreset } from "./getModelDetailPath";
import { buildColumnsFromSpecs } from "./panelColumnUtils";
import { FaExternalLinkAlt } from "react-icons/fa";
import { getUI } from '@/utils/contactUI';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

type Rec = Record<string, any>;

/** The orgs a contact belongs to through its own field of the same name. */
const ORG_ROLES = ['customer', 'vendor', 'manufacturer', 'rep'];

interface LinkedRecordsPanelProps {
  /** Model name to link (e.g. "item", "action", "touch", "document") */
  linkedModel: string;
  /** Parent model name (e.g. "order", "contact") */
  parentModel: string;
  /** Parent record ID */
  parentId: number;
  /** Override section label (default: capitalized linkedModel) */
  title?: string;
  /** Override section icon */
  icon?: string;
  /** Start collapsed (default true) */
  defaultCollapsed?: boolean;
  /** Collapse to one line when no records (default false) */
  collapseWhenEmpty?: boolean;
  /** Allow add/remove (default true) */
  editable?: boolean;
  /** The panel's own columns: one with a layout column's key takes its place; others come after. */
  extraColumns?: DbColumnDef<Rec>[];
  /** Callback after link changes */
  onLinksChanged?: (linkedIds: number[]) => void;
  /** Allow Option+Cmd+click to remove this panel */
  removable?: boolean;
  /** Called when panel is removed */
  onRemovePanel?: () => void;
  /** The rows are the records whose own field (this one) holds the parent's id. */
  byField?: string;
  /** The rows are the records whose parent_model, parent_id name the parent (questions). */
  byParent?: boolean;
  /** The parent as the form holds it: + add is inactive while it lacks what the door needs (madeInWaits). */
  parentRecord?: Rec | null;
  /** Rows from a service view rather than the model channel (inventory layers). */
  read?: (params: Record<string, unknown>) => Promise<Rec[]>;
  /** "+ add" picks a record of another model: the row is made under the parent with the picked
   *  id in `field` (a BOM component's child item). `values` adds what the pick supplies. */
  pick?: { model: string; field: string; values?: (picked: Rec, rows: Rec[]) => Record<string, unknown> };
  /** Count chips for this field's values above the rows; a click shows only that value. */
  chipField?: string;
  groupBy?: (r: Rec) => string;
  groupSummary?: (rows: Rec[]) => React.ReactNode;
  /** The panel's own buttons beside "+ add". */
  extraActions?: React.ReactNode;
  /** The panel's own content under the rows (a build form). */
  children?: React.ReactNode;
}

// ---------------------------------------------------------------------------
// Default columns — every model gets these; hamburger hides what's not needed
// ---------------------------------------------------------------------------

const MODEL_ICONS: Record<string, string> = {
  action: "📋", touch: "📞", document: "📄", contact: "👤",
  item: "📦", order: "🛒", invoice: "🧾", quote: "📝",
  purchase: "🏷️", receipt: "📥", workorder: "🔧", project: "📊",
  customer: "🏢", vendor: "🏭", manufacturer: "🏭", email: "✉️",
  serial: "🔢", package: "📦", cash: "💳", warehouse: "🏪", campaign: "📣",
  setting: "⚙️", report: "📈",
};

// ---------------------------------------------------------------------------
// Inline search for adding linked records
// ---------------------------------------------------------------------------

/** The one inline record search: type, pick a row (assign, pick, a contact panel's assign). */
export const RecordSearchInline: React.FC<{
  linkedModel: string;
  excludeIds: Set<number>;
  parentId?: number;
  onSelect: (record: Rec) => void;
  onClose: () => void;
}> = ({ linkedModel, excludeIds, parentId, onSelect, onClose }) => {
  const active = getUI<string>('theme.active', 'dark');
  const baseFontSize = getUI<number>(`theme.${active}.font.size`, 13);
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<Rec[]>([]);
  const [searching, setSearching] = useState(false);
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => { inputRef.current?.focus(); }, []);

  const doSearch = useCallback(async (q: string) => {
    if (q.length < 2) { setResults([]); return; }
    setSearching(true);
    try {
      const res = await getRecords(linkedModel, { keyword: q, limit: 10 }) as any;
      const records = (res?.results || []).filter((r: Rec) => !excludeIds.has(r.id) && r.id !== parentId);
      setResults(records);
    } catch { setResults([]); }
    setSearching(false);
  }, [linkedModel, excludeIds]);

  const handleInput = (val: string) => {
    setQuery(val);
    if (debounceRef.current) clearTimeout(debounceRef.current);
    debounceRef.current = setTimeout(() => doSearch(val), 300);
  };

  return (
    <div style={{ padding: '6px 12px', borderTop: '1px solid var(--db-border)' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
        <input
          ref={inputRef}
          type="text"
          value={query}
          onChange={(e) => handleInput(e.target.value)}
          placeholder={`Search ${linkedModel}...`}
          className="db-input"
          style={{ flex: 1, fontSize: baseFontSize - 2, padding: '3px 8px' }}
        />
        <button onClick={onClose} className="db-text-dim" style={{ fontSize: baseFontSize - 2 }}>Cancel</button>
      </div>
      {searching && <div style={{ fontSize: 10, color: 'var(--db-text-muted)', padding: '4px 0' }}>Searching...</div>}
      {results.length > 0 && (
        <div style={{ maxHeight: 160, overflowY: 'auto', marginTop: 4 }}>
          {results.map((r) => (
            <button
              key={r.id}
              onClick={() => { onSelect(r); setQuery(""); setResults([]); }}
              className="db-list-row"
              style={{ display: 'flex', gap: 8, padding: '4px 8px', width: '100%', textAlign: 'left', fontSize: baseFontSize - 2, cursor: 'pointer' }}
            >
              <span className="font-mono" style={{ width: 60, flexShrink: 0, color: 'var(--db-text-dim)' }}>
                {r.ida || `#${r.id}`}
              </span>
              <span className="truncate" style={{ flex: 1 }}>
                {r.name || r.attention || r.display_name || r.subject || r.title || r.description || ""}
              </span>
              {r.status && (
                <span style={{ fontSize: 10, color: 'var(--db-text-muted)' }}><ValueLabel model={linkedModel} field="status" value={r.status} /></span>
              )}
            </button>
          ))}
        </div>
      )}
    </div>
  );
};

// ---------------------------------------------------------------------------
// LinkedRecordsPanel
// ---------------------------------------------------------------------------

export const LinkedRecordsPanel: React.FC<LinkedRecordsPanelProps> = ({
  linkedModel,
  parentModel,
  parentId,
  title,
  icon,
  defaultCollapsed = true,
  collapseWhenEmpty = false,
  editable = true,
  extraColumns,
  onLinksChanged,
  removable = false,
  onRemovePanel,
  byField,
  byParent,
  parentRecord,
  read,
  pick,
  chipField,
  groupBy,
  groupSummary,
  extraActions,
  children,
}) => {
  const windowManager = useWindowManager();
  const dispatch = useDispatch();
  const [linkedIds, setLinkedIds] = useState<number[]>([]);
  const [assigning, setAssigning] = useState(false);
  const [settingPanelCols, setSettingPanelCols] = useState<DbColumnDef<Rec>[] | null>(null);
  const [settingLoaded, setSettingLoaded] = useState(false);
  const panelKey = `${parentModel}:${parentId}:${linkedModel}`;

  // Load panel columns from wc:model Setting → config.layout.panel
  const [settingsVersion, setSettingsVersion] = useState(0);

  // Listen for flush events — Alice or admin bumped dt_changed
  useEffect(() => {
    const handler = () => setSettingsVersion(v => v + 1);
    window.addEventListener('wc3-settings-changed', handler);
    return () => window.removeEventListener('wc3-settings-changed', handler);
  }, []);

  useEffect(() => {
    (async () => {
      try {
        const res = await getRecords('setting', {
          parent_model: linkedModel,
          purpose: 'wc:model',
          limit: 1,
        }) as any;
        const setting = res?.results?.[0] ?? res?.records?.[0];
        const panelSpecs = setting?.config?.layout?.panel;
        if (Array.isArray(panelSpecs) && panelSpecs.length > 0) {
          setSettingPanelCols(buildColumnsFromSpecs(panelSpecs, fieldBehaviorsOf(setting.config)) as DbColumnDef<Rec>[]);
        }
      } catch { /* no setting */ }
      setSettingLoaded(true);
    })();
  }, [linkedModel, settingsVersion]);

  // Dismiss this panel's search when another panel opens its search
  useEffect(() => {
    const handler = (e: Event) => {
      const detail = (e as CustomEvent).detail;
      if (detail?.panelKey && detail.panelKey !== panelKey) {
        setAssigning(false);
      }
    };
    window.addEventListener('panel-assign-opened', handler);
    return () => window.removeEventListener('panel-assign-opened', handler);
  }, [panelKey]);

  const openAssign = useCallback(() => {
    // Dismiss any other open assign panels first
    window.dispatchEvent(new CustomEvent('panel-assign-opened', { detail: { panelKey } }));
    setAssigning(true);
  }, [panelKey]);

  // The linked ids are the parent's refs.links.{linkedModel}; the rows are those records. One
  // read through the panel hook: a failure shows in the frame (it read as "none linked" before).
  const readLinked = useCallback(async (): Promise<Rec[]> => {
    if (byField || byParent || read) {
      const params = { ...(byParent ? { parent_model: parentModel } : {}), [byField || 'parent_id']: parentId, limit: 500 };
      const rows = read ? await read(params) : ((await getRecords(linkedModel, params)) as any)?.results || [];
      setLinkedIds(rows.map((r: Rec) => r.id));
      return rows;
    }
    const res = await getRecord(parentModel, parentId);
    const parent = res?.record || res;
    const links = parent?.refs?.links?.[linkedModel] || [];
    const ids: number[] = links.map((l: any) => typeof l === 'number' ? l : l?.id).filter(Boolean);
    setLinkedIds(ids);
    // A touch names its contact, its Action or its org in its own fields: those touches are the record's own,
    // and they are listed with the ones linked to it by hand (+ add, assign). The panel listed only the links,
    // so a touch logged in the touch dialog was counted on the badge and was in no list (browser pass m29,
    // defect 39). Both reads go through the model channel, so the role's own scope holds.
    const own = linkedModel === 'touch' ? touchesOf(parentModel, parentId) : null;
    const named: Rec[] = own ? ((await getRecords(linkedModel, { ...own, limit: 500 })) as { results?: Rec[] } | null)?.results || [] : [];
    const rest = ids.filter(id => !named.some(r => r.id === id));
    if (rest.length === 0) return named;
    const rows = await getRecords(linkedModel, { id__in: rest.join(','), limit: 100 }) as any;
    return [...named, ...(rows?.results || [])];
  }, [parentModel, parentId, linkedModel, byField, byParent, read]);
  const { viewRefusal, viewLimit, loading: accessLoading, hasModelAccess, getModelPermissions } = usePermissions();
  const refused = viewRefusal(linkedModel);
  // + add is not offered where the permissions answer says this role may not make the record: the same reading
  // the list's + Add and a form's use. A rep's touches tab offered it and the server refused it (browser pass
  // m29, defect 38).
  const mayAdd = !getModelPermissions(linkedModel) || hasModelAccess(linkedModel, 'create');
  const { records: readRows, loading, error: readError, refresh, status } = usePanelRecords<Rec>(linkedModel,
    { parentModel, parentId, linkedModel, byField },
    // No parent id yet (the record is still loading): wait, do not ask for record "undefined".
    { read: readLinked, enabled: parentId != null && !accessLoading && !refused });
  const error = refused || readError;
  const [chip, setChip] = useState('');
  const records = useMemo(() => {
    // Rows come in the model's list order (the server's: asked, config.orderby, sequence, newest).
    return chipField && chip ? readRows.filter(r => String(r[chipField] ?? '') === chip) : readRows;
  }, [readRows, chipField, chip]);
  const initialLoadDone = status.empty || records.length > 0 || !!error;

  // The parent's refs.links changed when the parent was saved, from any window.
  // A communication save can make another kind on the server (an email gives the contact its
  // domain), so each of the parent's communication panels reads again (Bill, 2026-12-11:
  // "Adding a domain in the contact did not populated it into the domain panel").
  useEffect(() => windowChannel.on('record-saved', ({ model, id }) => {
    if (model === parentModel && id === parentId) refresh();
    else if (model && model !== linkedModel && showsCommunication(parentModel, model)
      && showsCommunication(parentModel, linkedModel)) refresh();
  }), [parentModel, parentId, linkedModel, refresh]);

  // Save updated links to parent record, then read the server again. A refused save says so.
  const saveLinks = useCallback(async (newIds: number[]): Promise<boolean> => {
    const linkRefs = newIds.map(id => ({ id }));
    try {
      if (linkedModel === 'contact' && ORG_ROLES.includes(parentModel)) {
        // An org's contacts are the contacts' own customer/vendor/… field (Bill, 2026-10-17):
        // linking edits the contact; the org serves the list and stores no copy.
        const added = newIds.filter(id => !linkedIds.includes(id));
        const removed = linkedIds.filter(id => !newIds.includes(id));
        for (const id of added) await saveRecord('contact', { id, [parentModel]: parentId });
        for (const id of removed) await saveRecord('contact', { id, [parentModel]: { mode: 'delete' } });
      } else await saveRecord(parentModel, {
        id: parentId,
        [`refs.links.${linkedModel}`]: linkRefs,
      });
      onLinksChanged?.(newIds);
      return true;
    } catch (err: any) {
      dispatch(showToast({ message: `Could not save ${linkedModel} links: ${err?.response?.data?.message || err?.message || err}`, type: 'error' }));
      return false;
    } finally {
      refresh();
    }
  }, [parentModel, parentId, linkedModel, linkedIds, onLinksChanged, dispatch, refresh]);

  // Assign an existing record (search → link)
  const handleAssign = useCallback(async (record: Rec) => {
    if (await saveLinks([...linkedIds, record.id])) setAssigning(false);
  }, [linkedIds, saveLinks]);

  // + add (Bill, 2026-12-08): the panel says only where it is. The door sets the new record's own
  // field for the parent, or lists each record in the other's refs.links, and copies what the
  // parent holds (core/services/new.py _born_in). The browser names no field and writes no link,
  // except a panel whose rows are read by a field it was given (byField: a serial's item_id).
  const addOptions = useMemo(() => !editable || !mayAdd || !parentId ? null : {
    parent: byField ? { field: byField, id: parentId } : { model: parentModel, id: parentId },
    afterMade: () => { refresh(); },
  }, [editable, mayAdd, parentId, byField, parentModel, refresh]);
  const { onAdd: onAddCard, addCard } = usePanelAdd(linkedModel, addOptions);
  // + add by picking (a BOM's child item): the row is made with the parent and the pick at once.
  const [picking, setPicking] = useState(false);
  const onAdd = pick ? (editable && mayAdd ? () => setPicking(v => !v) : undefined) : onAddCard;
  const handlePick = useCallback(async (picked: Rec) => {
    if (!pick || !byField) return;
    try {
      await createRecord(linkedModel, pick.values?.(picked, readRows) || {}, { [byField]: parentId, [pick.field]: picked.id });
      setPicking(false);
    } catch (err: any) {
      dispatch(showToast({ message: `Could not add ${linkedModel}: ${err?.response?.data?.message || err?.message || err}`, type: 'error' }));
    } finally {
      refresh();
    }
  }, [pick, byField, linkedModel, parentId, readRows, dispatch, refresh]);
  const opener = usePanelOpen(linkedModel);
  const labelOf = (r: Rec) => String(r.name || r.attention || r.subject || r.ida || `#${r.id}`);

  // Remove a linked record
  // Open record in floating window — never navigate current view
  // Guard: never open yourself (same model + same ID = viewing yourself)
  const handleOpen = useCallback((record: Rec) => {
    if (linkedModel === parentModel && record.id === parentId) return;
    const path = getModelDetailPath(linkedModel, record.id);
    const title = getModelWindowTitle(linkedModel, record.id, record.ida, record.name || record.attention || record.subject);
    const options = getModelWindowPreset(linkedModel);
    windowManager.ensureWindow(path, title, options);
  }, [linkedModel, parentModel, parentId, windowManager]);

  // Remove panel — confirm if records are linked
  const handleRemovePanel = useCallback(() => {
    if (!removable || !onRemovePanel) return;
    if (linkedIds.length > 0) {
      const pm = linkedModel.endsWith('ch') || linkedModel.endsWith('sh') || linkedModel.endsWith('s') || linkedModel.endsWith('x')
        ? linkedModel + 'es' : linkedModel + 's';
      const label = title || pm.charAt(0).toUpperCase() + pm.slice(1);
      if (!confirm(`Remove ${label} panel? ${linkedIds.length} linked record${linkedIds.length !== 1 ? 's' : ''} will be unlinked.`)) return;
    }
    // Clear refs.links.{model} on the parent record
    saveRecord(parentModel, {
      id: parentId,
      [`refs.links.${linkedModel}`]: null,
    }).catch(() => {});
    onRemovePanel();
  }, [removable, onRemovePanel, linkedIds, linkedModel, parentModel, parentId, title]);

  const pluralModel = linkedModel.endsWith('s') ? linkedModel
    : linkedModel.endsWith('ch') || linkedModel.endsWith('sh') || linkedModel.endsWith('x')
    ? linkedModel + 'es' : linkedModel + 's';
  const sectionLabel = title || pluralModel.charAt(0).toUpperCase() + pluralModel.slice(1);
  const sectionIcon = icon || MODEL_ICONS[linkedModel] || "🔗";
  const excludeIds = new Set([...linkedIds, ...readRows.map(r => r.id)]);   // assign offers none already listed

  // Action column (open) — always present. No unlink here (Bill, 2026-12-09: "Remove the
  // "unlink" button that is dangerous"): one stray click broke a relationship.
  const actionCol: DbColumnDef<Rec> = {
    key: "_actions",
    label: "",
    width: "56px",
    render: (r) => (
      <span className="flex items-center gap-1" onClick={(e) => e.stopPropagation()}>
        <button type="button" title="Open" className="p-1 rounded transition-colors db-text-dim"
          onClick={() => handleOpen(r)}><FaExternalLinkAlt size={10} /></button>
      </span>
    ),
  };

  // Columns from Setting config.layout.panel — single source of truth
  // If no Setting exists, show a flag so Alice/WC_HQ can create one
  const columns = settingPanelCols
    ? [...settingPanelCols.map(c => extraColumns?.find(x => x.key === c.key) ?? c), actionCol,
      ...(extraColumns || []).filter(x => !settingPanelCols.some(c => c.key === x.key))]
    : [actionCol];  // minimal — missing panel definition

  const missingPanelDef = settingLoaded && !settingPanelCols;

  // Count chips: each value of chipField with its count; a click shows only that value.
  const counts = useMemo(() => {
    const c: Record<string, number> = {};
    if (chipField) for (const r of readRows) { const v = String(r[chipField] ?? ''); c[v] = (c[v] || 0) + 1; }
    return c;
  }, [readRows, chipField]);
  const chips = chipField && Object.keys(counts).length > 1 ? Object.entries(counts).map(([v, n]) => (
    <button key={v} type="button" className="db-section-header__action"
      style={chip === v ? { fontWeight: 700, textDecoration: 'underline' } : undefined}
      onClick={(e) => { e.stopPropagation(); setChip(chip === v ? '' : v); }}>{v || '—'} ({n})</button>
  )) : null;
  const panelActions = chips || extraActions ? <>{chips}{extraActions}</> : undefined;

  return (
    <DbColumns<Rec>
      storageKey={`panel:${parentModel}:${linkedModel}`}
      columns={columns}
      data={records}
      rowKey={(r) => r.id}
      onOpenRow={(r, el) => { if (!(linkedModel === parentModel && r.id === parentId)) opener.open(r.id, labelOf(r), el); }}
      onOpenWindow={(r) => opener.openWindow(r.id)}
      onMoveRow={(r, el) => opener.move(r.id, labelOf(r), el)}
      openKey={opener.openId}
      sectionLabel={sectionLabel}
      sectionIcon={sectionIcon}
      onAdd={onAdd}
      addWaits={madeInWaits(parentModel, parentRecord)}
      onAssign={editable && !byField && !byParent && !read ? openAssign : undefined}
      extraActions={panelActions}
      groupBy={groupBy}
      groupSummary={groupSummary}
      onRemove={removable ? handleRemovePanel : undefined}
      defaultCollapsed={collapseWhenEmpty && initialLoadDone ? records.length === 0 : defaultCollapsed}
      key={collapseWhenEmpty ? `${panelKey}-${initialLoadDone}-${records.length > 0}` : panelKey}
      compact
      loading={loading}
      error={error}
      onRetry={refresh}
      emptyMessage={viewLimit(linkedModel) ?? `No ${(sectionLabel || linkedModel).toLowerCase()} linked`}
    >
      {missingPanelDef && (
        <div className="px-3 py-2 db-font-xs font-mono" style={{ color: 'var(--db-accent-red, #e05252)', background: 'var(--db-surface-alt)' }}>
          missing: setting.config.layout.panel for {linkedModel} — run seed_layouts or ask Alice
        </div>
      )}
      {assigning && (
        <RecordSearchInline
          linkedModel={linkedModel}
          excludeIds={excludeIds}
          parentId={linkedModel === parentModel ? parentId : undefined}
          onSelect={handleAssign}
          onClose={() => setAssigning(false)}
        />
      )}
      {picking && pick && (
        <RecordSearchInline
          linkedModel={pick.model}
          excludeIds={new Set(readRows.map(r => Number(r[pick.field] ?? r[pick.field.replace(/_id$/, '')])).filter(Boolean))}
          parentId={pick.model === parentModel ? parentId : undefined}
          onSelect={handlePick}
          onClose={() => setPicking(false)}
        />
      )}
      {madeInWaits(parentModel, parentRecord)
        ? (children ? <div className="px-3 py-1 text-xs db-text-dim" data-wc="panel-waits">{madeInWaits(parentModel, parentRecord)}</div> : null)
        : children}
      {addCard}
      {opener.recordCard}
    </DbColumns>
  );
};

export default LinkedRecordsPanel;
