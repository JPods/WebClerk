/* LastChecked: 2026-09-09 | WhereUsed: DbForm | WhoCreated: Claude */
import React, { useState, useRef } from 'react';
import { labelOfValue, type SelectOption } from '@/utils/fieldBehaviorsOf';
import { formatDt, formatField, type FieldType } from '@/utils/fieldFormatters';
import { WIDGETS } from '@/components/widgets';
import { useFormatting } from '@/context/FormattingContext';
import { SHIPPED_FORMATTING, fieldFormatting, type Formatting } from '@/utils/formatting';
import { getRecords } from '@/api/wcapi';

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/** Resolve a dot-notation field path with optional [N] leaf extraction.
 *
 * "config.ship_to.company"  → data.config.ship_to.company
 * "assigned_to[0]"          → first value of data.assigned_to (object or array)
 * "comments.process[0]"     → first value of data.comments.process
 *
 * [N] on an object returns Object.values(obj)[N].
 * [N] on an array returns arr[N].
 * Result is always a scalar — if the leaf is still an object, recurse to first scalar.
 */
export function getNestedValue(data: any, path: string): unknown {
  if (!data || !path) return undefined;

  // Split off trailing [N] index
  const bracketMatch = path.match(/^(.+)\[(\d+)\]$/);
  const cleanPath = bracketMatch ? bracketMatch[1] : path;
  const leafIndex = bracketMatch ? parseInt(bracketMatch[2], 10) : null;

  const val = cleanPath.split('.').reduce((obj: any, key: string) => obj?.[key], data);

  if (leafIndex === null) return val;
  if (val == null) return undefined;

  // Extract the Nth value from object or array
  const values = Array.isArray(val) ? val : typeof val === 'object' ? Object.values(val) : [val];
  let leaf = values[leafIndex];

  // If the leaf is still an object, drill to first scalar
  while (leaf != null && typeof leaf === 'object' && !Array.isArray(leaf)) {
    const inner = Object.values(leaf);
    if (inner.length === 0) break;
    leaf = inner[0];
  }

  return leaf;
}

/** Extract first scalar value from an object/array. Shows value only, no key. */
function _firstScalar(val: any): string {
  if (val == null) return '—';
  if (typeof val !== 'object') return String(val);
  const values = Array.isArray(val) ? val : Object.values(val);
  for (const v of values) {
    if (v == null) continue;
    if (typeof v !== 'object') return String(v);
    return _firstScalar(v);
  }
  return '—';
}

/** Format epoch ms or ISO string to readable date */
export function formatDate(val: unknown, fmt: Formatting = SHIPPED_FORMATTING): string {
  if (val == null) return '—';
  let d: Date;
  if (typeof val === 'number') {
    // Epoch ms (> 1e12) or epoch seconds (< 1e12)
    d = new Date(val > 1e12 ? val : val * 1000);
  } else if (typeof val === 'string') {
    d = new Date(val);
  } else {
    return String(val);
  }
  if (isNaN(d.getTime())) return String(val);
  return formatDt(val, (fmt as any).time ? 'datetime' : 'date', undefined, fmt);
}

/** Fields that should be formatted as dates */
export const DATE_FIELDS = new Set(['dt_created', 'dt_modified', 'dt_needed', 'Date Ord', 'Need By']);

/** Fields that should be formatted as phone numbers */
const PHONE_FIELDS = new Set(['phone', 'phone_cell', 'fax', 'number']);

/** Detect format type from field name */
function detectFormatType(field: string, label: string): FieldType | null {
  const fl = field.toLowerCase();
  const ll = label.toLowerCase();
  if (PHONE_FIELDS.has(fl) || fl.includes('phone') || fl.includes('fax') || ll === 'phone' || ll === 'fax') return 'phone';
  if (fl === 'email' || fl.includes('email') || ll === 'email') return 'email';
  if (fl === 'zip' || fl === 'postal_code' || ll === 'zip') return 'zip';
  return null;
}

// ---------------------------------------------------------------------------
// Label styles
// ---------------------------------------------------------------------------

// Label style convention:
//   readonly/system = italic (system-managed, admin edits via JSON)
//   action          = green  (phone/email/address/url — click launches)
//   select          = blue   (dropdown)
//   search          = bold   (reserved for toolbar search)
//   editable        = normal
// Colors from company prefs.layout.label_styles, with dark mode variants
export const LABEL_STYLES: Record<string, { light: string; dark: string; fontWeight?: number; fontStyle?: string }> = {
  select:   { light: '#1e40af', dark: '#60a5fa' },
  action:   { light: '#166534', dark: '#4ade80' },
  search:   { light: '#64748b', dark: '#94a3b8', fontWeight: 700 },
  readonly: { light: '#94a3b8', dark: '#64748b', fontStyle: 'italic' },
  editable: { light: '#64748b', dark: '#94a3b8' },
};

// Map behavior types to label style categories
const BEHAVIOR_TO_LABEL: Record<string, string> = {
  // System-managed — italic
  readonly: 'readonly', hidden: 'readonly',
  timestamp: 'readonly',    // dt_created, dt_modified, etc.
  // Actionable — green (click launches something)
  email: 'action', phone: 'action', address: 'action',
  url: 'action', geo: 'action',
  // Select — blue
  select: 'select', lookup: 'select',
  // Search — bold (toolbar, not field labels)
  search: 'search',
  // Everything else (text, textarea, number, i18n, json, json-tree, currency,
  // boolean, date, percentage, editor) → editable (normal gray)
};

// A record's links to an org, each searched and opened as its own role
const ORG_ROLES = ['customer', 'vendor', 'manufacturer', 'rep'];

// Detect label style from field name or label — universal conventions
// These fire regardless of model or behavior config
// Checked against both field leaf name AND label prop
const _NAME_TO_TYPE: Record<string, string> = {
  phone: 'action', phone_cell: 'action', fax: 'action',
  number: 'action',   // phones.*.number
  email: 'action',
  address: 'action', address_full: 'action', full_address: 'action',
  website: 'action', url: 'action',
};

/** Resolve label style from behavior type. */
export function labelStyleForBehavior(behaviorType?: string): string {
  if (!behaviorType) return 'editable';
  return BEHAVIOR_TO_LABEL[behaviorType] || 'editable';
}

/** Get label style object — callable from loops (not a hook). */
export function getLabelStyle(fieldType?: string): { color: string; fontWeight?: number; fontStyle?: string } {
  const isDark = document.documentElement.classList.contains('dark')
    || !!document.querySelector('[data-theme="dark"]');
  const style = LABEL_STYLES[fieldType || 'editable'] || LABEL_STYLES.editable;
  return {
    color: isDark ? style.dark : style.light,
    fontWeight: style.fontWeight,
    fontStyle: style.fontStyle as any,
  };
}

export const useLabelStyle = (fieldType?: string) => {
  // Check both Tailwind dark class AND DataBrowser data-theme attribute
  const isDark = document.documentElement.classList.contains('dark')
    || !!document.querySelector('[data-theme="dark"]');
  const style = LABEL_STYLES[fieldType || 'editable'] || LABEL_STYLES.editable;
  return {
    color: isDark ? style.dark : style.light,
    fontWeight: style.fontWeight,
    fontStyle: style.fontStyle as any,
  };
};

// ---------------------------------------------------------------------------
// FieldRow component
// ---------------------------------------------------------------------------

/** Envelopes a journalized document locks: its total and the values that make it up.
 *  Mirrors apps/core/views/field_rules_view.JOURNALIZED_LOCKED; the endpoint
 *  wcapi/<model_name>/fields/?id=<pk> is authoritative. */
export const JOURNALIZED_LOCKED = ['totals', 'quantity', 'price', 'cost', 'tax', 'commission'];

/** What this record's own state locks. Cash, comments and operational fields stay open. */
export function lockedFieldsForRecord(record: any): string[] {
  return record?.dt_journaled ? JOURNALIZED_LOCKED : [];
}

/** A card's label column is as wide as its longest label, not a fixed 110px (Bill, 2026-11-14:
 *  wasted space). The card sets this on its box; each FieldRow inside reads --wc-label-ch. */
export function labelColumnStyle(labels: string[]): React.CSSProperties {
  const longest = labels.reduce((n, l) => Math.max(n, (l || '').length), 0);
  return { ['--wc-label-ch' as any]: Math.min(Math.max(longest + 0.5, 4), 18) };
}

export interface FieldRowProps {
  field: string;
  label: string;
  data: any;
  isEditing: boolean;
  options?: SelectOption[];   // a select's entries (selectOptionsOf): the label is shown, the value stored
  fieldType?: string;  // select | action | search | readonly | editable
  /** A lookup field: the model searched and which field of the found record is stored. */
  lookup?: { model: string; valueField?: 'id' | 'ida'; display?: string; pick?: 'list' | 'search' };
  /** Envelopes this record's own state locks (a journalized document locks its totals
   *  and the values that make them up). A viewable-but-not-editable field reads italic. */
  lockedFields?: string[];
  help?: string;       // Shift+hover shows Alice's field help
  onChange: (field: string, value: unknown) => void;
  /** A value kept in its own record (a contact's phone, address, domain): shown read-only,
   *  and a click opens that record's card beside this button — the one place it is edited
   *  (Bill, 2026-10-16). */
  onOpen?: (anchor: HTMLElement) => void;
  /** An org search that found nothing offers to make one from this record (a contact):
   *  the backend saves it populated and links it (Bill, 2026-10-16). */
  onCreateOrg?: (field: string, typed: string) => void;
  /** A system stamp this login may change on this record (an admin or superuser's document
   *  date before journalizing, utils/documentDate): a lock button opens the date widget. */
  unlockable?: boolean;
}

const FieldRow: React.FC<FieldRowProps> = ({ field, label, data, isEditing, options, fieldType, lookup, lockedFields, help, onChange, onOpen, onCreateOrg, unlockable }) => {
  const fmt = fieldFormatting(useFormatting(), field);
  const [showHelp, setShowHelp] = useState(false);
  const [copyNote, setCopyNote] = useState<string | null>(null);
  const [refUnlocked, setRefUnlocked] = useState(false);
  const [stampUnlocked, setStampUnlocked] = useState(false);
  const [orgQuery, setOrgQuery] = useState('');
  const [orgResults, setOrgResults] = useState<any[]>([]);
  const [orgSearching, setOrgSearching] = useState(false);
  const [orgError, setOrgError] = useState('');
  const orgTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const val = (field.includes('.') || field.includes('[')) ? getNestedValue(data, field) : data?.[field];

  // Label click: plain=action launch, Shift=help, Cmd=copy path
  const handleLabelClick = (e: React.MouseEvent) => {
    if ((e.metaKey || e.ctrlKey) && !e.shiftKey) {
      e.preventDefault();
      e.stopPropagation();
      // Cmd/Ctrl+click on record reference fields → open in new window
      const leaf = field.split('.').pop()?.replace(/\[\d+\]$/, '') || '';
      if (val && typeof val === 'object' && (val as any).id && !ORG_ROLES.includes(leaf)) {
        // Map field names to their model routes (org roles open on a plain click)
        const FIELD_TO_ROUTE: Record<string, string> = { company: 'customer', employee: 'contact' };
        const route = FIELD_TO_ROUTE[leaf] || leaf;
        window.open(`/${route}?id=${(val as any).id}`, '_blank');
        return;
      }
      // Cmd/Ctrl+click → copy field path to clipboard
      navigator.clipboard.writeText(field).catch(() => {});
      return;
    }
    if (e.shiftKey && !(e.metaKey || e.ctrlKey)) {
      // Shift+click → field help (if available)
      e.preventDefault();
      e.stopPropagation();
      if (help) setShowHelp(prev => !prev);
      return;
    }
    // Plain click on action labels — launch tel/mailto/maps + copy to clipboard
    const leafN = field.split('.').pop()?.replace(/\[\d+\]$/, '') || '';
    // A linked customer/vendor/manufacturer/rep opens in another browser window (Bill, 2026-10-17)
    if (ORG_ROLES.includes(leafN) && val && typeof val === 'object' && (val as any).id) {
      window.open(`/${leafN}/${(val as any).id}`, '_blank');
      return;
    }
    const actionKey = leafN || label;  // check both
    const strVal = typeof val === 'string' ? val : _firstScalar(val);
    if (!strVal || strVal === '—') return;
    if (['phone', 'phone_cell', 'fax', 'number'].includes(actionKey) || label === 'phone') {
      navigator.clipboard.writeText(strVal).catch(() => {});
      setCopyNote(`Copied ${strVal}`);
      setTimeout(() => setCopyNote(null), 3000);
    } else if (actionKey === 'email' || label === 'email') {
      navigator.clipboard.writeText(strVal).catch(() => {});
      setCopyNote('Copied — opening email');
      setTimeout(() => setCopyNote(null), 2000);
      window.open(`mailto:${strVal}`, '_blank');
    } else if (['address', 'address_full', 'full_address'].includes(actionKey) || label === 'address') {
      navigator.clipboard.writeText(strVal).catch(() => {});
      setCopyNote('Copied — opening maps');
      setTimeout(() => setCopyNote(null), 2000);
      window.open(`https://maps.apple.com/?q=${encodeURIComponent(strVal)}`, '_blank');
    } else if (['website', 'url'].includes(actionKey)) {
      const href = strVal.startsWith('http') ? strVal : `https://${strVal}`;
      window.open(href, '_blank');
    }
  };
  const isDate = field.startsWith('dt_') || DATE_FIELDS.has(field) || DATE_FIELDS.has(label)
    || fieldType === 'date' || fieldType === 'timestamp';
  // A dt_ with no declared behavior is shown, not typed (declare a plan date in field_behaviors).
  // assigned_to is a roster of people, picked from staff (Bill, 2026-11-28) on every form and card.
  const isRoster = (field.split('.').pop() || field) === 'assigned_to';
  const widgetType = isRoster ? 'contact-select' : fieldType || (isDate ? 'timestamp' : undefined);
  const fmtType = detectFormatType(field, label);
  const displayVal = val == null ? '—'
    : options && typeof val !== 'object' ? labelOfValue(options, val) || '—'
    : isDate ? formatDate(val, fmt)
    : fmtType ? formatField(val, fmtType, field) || '—'
    : typeof val === 'object' ? (val as any)?.name || (val as any)?.display_name || (val as any)?.ida || _firstScalar(val)
    : String(val);
  // Derive field type: explicit > name convention > has options > editable
  // Check both field path leaf AND label for actionable field detection
  const leafName = field.split('.').pop()?.replace(/\[\d+\]$/, '') || field;
  const nameType = _NAME_TO_TYPE[leafName] || _NAME_TO_TYPE[label];
  const isRecordRef = val && typeof val === 'object' && (val as any)?.id;
  const baseType = fieldType || nameType || (options ? 'select' : (isRecordRef ? 'action' : 'editable'));
  // Viewable but not editable reads as readonly: italic label, no input (Bill, 2026-09-17)
  const isLocked = (lockedFields || []).some(
    (locked) => field === locked || field.startsWith(`${locked}.`));
  const resolvedType = isLocked ? 'readonly' : baseType;
  // A label keeps its colour when it cannot be entered: italic says "not enterable", the
  // colour still says what the field is — blue a choice, green something to act on
  // (Bill, 2026-11-14).
  const kind = [nameType, options ? 'select' : '', isRecordRef ? 'action' : '', baseType]
    .find((t) => t === 'select' || t === 'action');
  const plainStyle = useLabelStyle(resolvedType);
  const kindStyle = useLabelStyle(kind || resolvedType);
  const labelStyle = resolvedType === 'readonly' && kind
    ? { ...kindStyle, fontStyle: 'italic' as const } : plainStyle;
  const isClickable = resolvedType === 'select' || resolvedType === 'action' || resolvedType === 'search';
  // Show field path: always as title tooltip, visible subscript when data-show-paths is set
  const pathDisplay = field;

  return (
    <div className="flex items-baseline gap-2 py-0.5 relative group" data-field-path={field}>
      {/* Label always visible — value area changes based on edit mode and field type */}
      <span
        className={`db-font-xs font-medium shrink-0 text-right truncate ${isClickable ? 'hover:underline cursor-pointer' : ''}`}
        style={{ ...labelStyle, width: 'calc(var(--wc-label-ch, 18) * 1ch)', maxWidth: 110 }}
        title={`${label} → ${pathDisplay}  |  ${ORG_ROLES.includes(leafName) && isRecordRef ? 'click: open in new window  |  ' : ''}Cmd+click: copy path`}
        onMouseDown={(e) => { if (e.shiftKey) e.preventDefault(); }}
        onClick={handleLabelClick}
        onMouseEnter={(e) => { if (e.shiftKey && help) setShowHelp(true); }}
        onMouseLeave={() => setShowHelp(false)}
        onMouseMove={(e) => { if (!e.shiftKey) setShowHelp(false); else if (help) setShowHelp(true); }}
      >{label}</span>
      {showHelp && help && (
        <div className="absolute left-20 top-0 z-50 db-font-xs px-2 py-1 rounded shadow-lg max-w-64 whitespace-normal leading-relaxed"
          style={{ background: 'var(--db-surface-alt, #1e293b)', color: 'var(--db-text, #fff)', border: '1px solid var(--db-border, #334155)' }}>
          {help}
        </div>
      )}
      {copyNote && (
        <div className="absolute left-20 top-0 z-50 db-font-xs px-2 py-1 rounded shadow-lg whitespace-nowrap"
          style={{ background: '#166534', color: '#fff', border: '1px solid #22c55e' }}>
          {copyNote}
        </div>
      )}
      {/* Record reference field — locked when populated, searchable when empty */}
      {(() => {
        // A stamp this login may change: locked shows it with 🔒; unlocked is the date widget.
        if (unlockable && isEditing) {
          const Widget = WIDGETS[stampUnlocked ? 'date' : 'timestamp'];
          return (
            <div className="flex-1 flex items-center gap-1 min-w-0" data-wc={`unlockable-${field}`}>
              <div className="flex-1 min-w-0">
                <Widget name={field} value={val} onChange={(v: unknown) => onChange(field, v)}
                  disabled={!stampUnlocked} record={data} />
              </div>
              <button type="button" className="db-font-xs px-1 text-slate-400 hover:text-blue-500"
                data-wc={stampUnlocked ? `lock-${field}` : `unlock-${field}`}
                title={stampUnlocked ? 'Lock (keep this date)' : 'Unlock to change (admin, before journalizing)'}
                onClick={() => setStampUnlocked(!stampUnlocked)}>{stampUnlocked ? '🔓' : '🔒'}</button>
            </div>
          );
        }
        if (onOpen) {
          const shown = typeof displayVal === 'string' && displayVal !== '—' ? displayVal.split('|')[0] : '';
          return (
            <button type="button" onClick={e => onOpen(e.currentTarget)} data-source={pathDisplay}
              className="flex-1 min-w-0 truncate text-left db-font-sm px-2 py-0.5 rounded hover:underline"
              style={{ color: shown ? 'var(--db-text, #1e293b)' : 'var(--db-text-muted, #6c757d)',
                       border: '1px dashed var(--db-border, #cbd5e1)', background: 'transparent' }}
              title={shown ? `Open ${label} to edit` : `Add ${label}`}>
              {shown || `+ add ${label}`}
            </button>
          );
        }
        const isAffiliation = ORG_ROLES.includes(leafName);
        // Each affiliation searches its own role: contact.customer finds customers.
        const doSearch = (q: string) => {
          setOrgQuery(q);
          setOrgError('');
          if (orgTimerRef.current) clearTimeout(orgTimerRef.current);
          if (!q || q.length < 2) { setOrgResults([]); return; }
          orgTimerRef.current = setTimeout(async () => {
            setOrgSearching(true);
            try {
              const res = await getRecords(leafName, { keyword: q, limit: 10 });
              setOrgResults(res?.results || []);
            } catch (err: any) {
              // A failed search is not "no results" — say so, or the user makes a duplicate.
              setOrgResults([]);
              setOrgError(err?.message || `Search of ${leafName} failed`);
            }
            setOrgSearching(false);
          }, 300);
        };

        // Held in the shape the GET serves, so the field shows locked with the company's name.
        const handleOrgSelect = (record: any) => {
          onChange(field, { id: record.id, ida: record.ida,
                            name: record.display_name || record.company || record.ida || `#${record.id}` });
          setOrgQuery(''); setOrgResults([]); setRefUnlocked(false);
        };

        const searchInput = (showLockBtn: boolean) => (
          <div className="flex-1 relative min-w-0 flex items-center gap-1">
            <div className="flex-1 relative min-w-0">
              <input type="text" value={orgQuery}
                placeholder={`Search ${label}...`}
                onChange={(e) => doSearch(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Escape') { setOrgQuery(''); setOrgResults([]); if (showLockBtn) setRefUnlocked(false); } }}
                autoFocus
                className="w-full db-font-sm px-2 py-0.5 rounded"
                style={{ border: `1px solid var(--db-${showLockBtn ? 'accent' : 'border'}, #cbd5e1)`, background: 'var(--db-surface-alt, #fff)', color: 'var(--db-text, #1e293b)' }}
              />
              {orgSearching && <span className="absolute right-2 top-0.5 db-font-xs text-slate-400">...</span>}
              {orgResults.length > 0 && (
                <div className="absolute top-7 left-0 w-80 rounded shadow-lg z-50 max-h-48 overflow-y-auto"
                  style={{ background: 'var(--db-surface, #fff)', border: '1px solid var(--db-border)' }}>
                  {orgResults.map((c: any) => (
                    <button key={c.id} type="button"
                      className="w-full text-left px-3 py-1.5 db-font-sm last:border-0"
                      style={{ borderBottom: '1px solid var(--db-border-light)' }}
                      onMouseEnter={(e) => (e.currentTarget.style.background = 'var(--db-row-hover, #f1f5f9)')}
                      onMouseLeave={(e) => (e.currentTarget.style.background = 'transparent')}
                      onClick={() => handleOrgSelect(c)}
                    >
                      <span className="font-medium" style={{ color: 'var(--db-text)' }}>
                        {c.display_name || c.company || c.ida || `#${c.id}`}
                      </span>
                      <span className="font-mono db-font-xs ml-2" style={{ color: 'var(--db-text-dim)' }}>#{c.id}</span>
                    </button>
                  ))}
                </div>
              )}
              {orgError && !orgSearching && (
                <div className="absolute top-7 left-0 w-56 rounded shadow-lg z-50 px-3 py-1.5 db-font-sm"
                  style={{ background: 'var(--db-surface)', border: '1px solid var(--db-danger, #dc2626)', color: 'var(--db-danger, #dc2626)' }}>
                  {orgError}
                </div>
              )}
              {orgQuery.length >= 2 && !orgSearching && !orgError && orgResults.length === 0 && (
                <div className="absolute top-7 left-0 w-56 rounded shadow-lg z-50 px-3 py-1.5 db-font-sm"
                  style={{ background: 'var(--db-surface)', border: '1px solid var(--db-border)', color: 'var(--db-text-muted)' }}>
                  No results
                  {onCreateOrg && (
                    <button type="button" className="block w-full text-left mt-1 hover:underline"
                      style={{ color: 'var(--db-accent, #2563eb)' }}
                      onMouseDown={e => e.preventDefault()}
                      onClick={() => { onCreateOrg(leafName, orgQuery.trim()); setOrgQuery(''); setOrgResults([]); setRefUnlocked(false); }}>
                      + new {leafName} "{orgQuery.trim()}"
                    </button>
                  )}
                </div>
              )}
            </div>
            {showLockBtn && (
              <>
                <button type="button" className="db-font-xs px-1 text-slate-400 hover:text-blue-500"
                  title="Lock (keep current)" onClick={() => { setRefUnlocked(false); setOrgQuery(''); setOrgResults([]); }}>🔓</button>
                <button type="button" className="db-font-xs px-1 text-slate-400 hover:text-red-500"
                  title="Clear" onClick={() => { onChange(field, null); setRefUnlocked(false); setOrgQuery(''); setOrgResults([]); }}>✕</button>
              </>
            )}
          </div>
        );

        if (isRecordRef && !refUnlocked) {
          return (
            <div className="flex-1 flex items-center gap-1 min-w-0">
              <span className="db-font-sm truncate" style={{ color: 'var(--db-text, #1e293b)' }}>
                {(val as any)?.name || (val as any)?.ida || '—'}
              </span>
              {isEditing && (
                <button type="button" className="db-font-xs px-1 text-slate-400 hover:text-red-500"
                  title="Unlock to change" onClick={() => setRefUnlocked(true)}>🔒</button>
              )}
            </div>
          );
        }
        if (refUnlocked) return searchInput(true);
        if (isAffiliation && !val && isEditing) return searchInput(false);
        return null;
      })() ||
      /* The registry's widget for the type; a dt_ with no declared type is a plan date (DtWidget) */
      (widgetType && WIDGETS[widgetType] ? (() => {
        const Widget = WIDGETS[widgetType];
        // For readonly widgets, pass formatted display value (dates, phones, etc.)
        const widgetValue = widgetType === 'readonly' ? displayVal : val;
        return (
          <div className="flex-1 min-w-0">
            <Widget
              name={field}
              value={widgetValue}
              onChange={(v: unknown) => onChange(field, v)}
              disabled={!isEditing || isLocked}
              record={data}
              options={options}
              model={lookup?.model}
              valueField={lookup?.valueField}
              displayField={lookup?.display}
              pick={lookup?.pick}
            />
          </div>
        );
      })() : options ? (
        <select
          value={typeof val === 'object' ? _firstScalar(val) : (val || '')}
          onChange={(e) => onChange(field, e.target.value)}
          className="flex-1 db-font-sm px-2 py-0.5 rounded cursor-pointer min-w-0"
          style={{ border: '1px solid var(--db-border, #cbd5e1)', background: 'var(--db-surface-alt, #fff)', color: 'var(--db-text, #1e293b)' }}
          title={pathDisplay}
          data-source={pathDisplay}
        >
          <option value="">—</option>
          {options.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
        </select>
      ) : isEditing && !isLocked ? (
        <input
          type="text"
          value={displayVal === '—' ? '' : displayVal}
          onChange={(e) => onChange(field, e.target.value)}
          className="flex-1 db-font-sm px-2 py-0.5 rounded min-w-0"
          style={{ border: '1px solid var(--db-border, #cbd5e1)', background: 'var(--db-surface-alt, #fff)', color: 'var(--db-text, #1e293b)' }}
          title={pathDisplay}
          data-source={pathDisplay}
        />
      ) : (
        <span className="flex-1 db-font-sm min-w-0 truncate" style={{ color: 'var(--db-text, #1e293b)' }} title={isDate && val ? formatDt(val, 'datetime') : pathDisplay}>{typeof displayVal === 'string' ? displayVal.split('|')[0] : displayVal}</span>
      ))}
    </div>
  );
};

export default FieldRow;
