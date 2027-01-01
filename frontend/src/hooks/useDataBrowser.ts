/**
 * useDataBrowser — all state and data management for the DataBrowser.
 *
 * Extracts: model selection, records fetch, search, sort, pagination,
 * field config, named layouts, subset filtering, CRUD, field behaviors.
 *
 * Reusable — any page that needs a model browser can call this hook.
 */
import { BASELINE_DATE } from '@/utils/baselineDate';
import { SHIPPED_FORMATTING, companyFormatting, formattingOf, type Formatting } from '@/utils/formatting';
import { fieldBehaviorsOf } from '@/utils/fieldBehaviorsOf';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useDispatch, useSelector } from 'react-redux';
import { showToast } from '@/store/slices/toastSlice';
import type { RootState } from '@/store';
import { useSearchParams, useParams, useNavigate } from 'react-router-dom';
import { useWindowPath } from '@/context/WindowPathContext';
import { useWindowManagerSafe } from '@/context/WindowManagerContext';
import { dbLog } from '@/utils/dbLog';
import { changedFields } from '@/utils/changedFields';
import { refusalMessage } from '@/hooks/useRecordForm';
import {
  getModelNames,
  getModelDetail,
  getRecords,
  getRecord,
  saveRecord,
  deleteRecord,
  refusedFrom,
  savesField,
} from '@/api/wcapi';
import { readEveryPage } from '@/api/everyRecord';
import type { PjpvFieldMeta } from '@/api/wcapi';
import { useSchemaFormats, type SchemaFormatMap } from '@/hooks/useSchemaFormats';
import { useMayView } from '@/context/PermissionsContext';
import apiClient from "@/api/axios";

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export type WorkbenchRecord = { id?: number | string; [key: string]: unknown };

/** Field specification — each field is an object with display properties */
export type FieldSpec = {
  field: string;
  label?: string;    // column header label; default: field name (flat) or ".leaf" (dot-path)
  width?: number;
  minWidth?: number;
  maxWidth?: number;
  color?: string | Record<string, string> | null;  // static, value-based map, or null
  align?: 'left' | 'center' | 'right';
  visible?: boolean;
  format?: 'currency' | 'percent' | 'date' | 'number' | 'json' | 'phone' | 'masked' | null;
  wrap?: boolean;  // true = word-wrap, false/undefined = truncate with ellipsis
  frozen?: boolean;
  summary?: 'sum' | 'avg' | 'count' | null;
  alice_note?: string;
  // typeHint removed — behavioral property belongs in Pydantic schema
  // (json_schema_extra.widget). Renderer reads from schema field_behaviors.
};

// ---------------------------------------------------------------------------
// Schema-to-format mapping — converts PJPV widget to FieldSpec format
// ---------------------------------------------------------------------------

const WIDGET_TO_FORMAT: Record<string, FieldSpec['format']> = {
  currency: 'currency',
  percent: 'percent',
  number: 'number',
  date: 'date',
  phone: 'phone',
  json: 'json',
  masked: 'masked',
};

const WIDGET_TO_ALIGN: Record<string, FieldSpec['align']> = {
  currency: 'right',
  percent: 'right',
  number: 'right',
};

/**
 * Look up schema-declared format for a field.
 * Tries exact path first (e.g. "totals.total"), then bare leaf name.
 */
function schemaFormat(field: string, schemaMap?: SchemaFormatMap): Partial<FieldSpec> | null {
  if (!schemaMap || !Object.keys(schemaMap).length) return null;

  // Try exact match (works for both "totals.total" and bare "total")
  let meta: PjpvFieldMeta | undefined = schemaMap[field];

  // For dot-path fields, also try bare leaf as fallback
  if (!meta && field.includes('.')) {
    const leaf = field.split('.').pop() || '';
    meta = schemaMap[leaf];
  }

  if (!meta) return null;

  const format = WIDGET_TO_FORMAT[meta.widget] || null;
  const align = WIDGET_TO_ALIGN[meta.widget];
  const result: Partial<FieldSpec> = {};
  if (format) result.format = format;
  if (align) result.align = align;
  if (format === 'currency') result.width = 100;
  if (format === 'percent') result.width = 80;
  if (format === 'number') result.width = 70;
  return Object.keys(result).length ? result : null;
}

// ---------------------------------------------------------------------------
// Layout-only defaults by field name — NO FORMAT GUESSING.
// Format must come from Pydantic schema (PJPV discipline).
// Only provides width and alignment hints for reasonable column sizing.
// If a field renders as plain text, it needs a schema declaration.
// ---------------------------------------------------------------------------

function _nameGuessFieldSpec(field: string): Partial<FieldSpec> {
  const fl = field.toLowerCase();

  // Log undeclared fields in development
  if (process.env.NODE_ENV === 'development') {
    console.warn(`[PJPV] No schema declaration for field: ${field} — add to Pydantic schema`);
  }

  // Layout-only hints: width + alignment. NEVER format.
  if (fl === 'display_name' || fl === 'company' || fl === 'name') return { width: 180, align: 'left' };
  if (fl === 'name_first' || fl === 'name_last') return { width: 120, align: 'left' };
  if (fl === 'ida' || fl === 'sku') return { width: 100, align: 'left' };
  if (fl === 'id') return { width: 60, align: 'right' };
  if (fl === 'description' || fl === 'title') return { width: 220, align: 'left' };
  if (fl === 'status' || fl === 'type' || fl === 'category') return { width: 100, align: 'left' };
  if (fl === 'uuid') return { width: 100, align: 'left' };
  if (fl.startsWith('is_')) return { width: 50, align: 'center' };

  // JSON blobs — narrow in list
  if (fl === 'metadata' || fl === 'refs' || fl === 'prefs' || fl === 'actions' || fl === 'config'
    || fl === 'comments' || fl === 'totals' || fl === 'financial')
    return { width: 60, align: 'left' };

  // Default: modest width, no format and no alignment. The cell decides (cellAlign): a number
  // is right-justified, text left. A 'left' here was saved into every layout it touched.
  return { width: 120 };
}

/**
 * Get default field spec: schema metadata is authoritative.
 *
 * PJPV discipline: format comes from Pydantic schema only.
 * Fallback provides layout hints (width, align) but never format.
 * If a field renders as plain text, it needs a schema declaration.
 */
export function getDefaultFieldSpec(field: string, schemaMap?: SchemaFormatMap): Partial<FieldSpec> {
  const fromSchema = schemaFormat(field, schemaMap);
  const fromName = _nameGuessFieldSpec(field);

  if (fromSchema) {
    // Schema wins for format/align/width; name-guess fills layout-only props
    return { ...fromName, ...fromSchema };
  }

  return fromName;
}

/** Apply smart defaults to a FieldSpec — user-set values always win */
export function applyFieldDefaults(spec: FieldSpec, schemaMap?: SchemaFormatMap): FieldSpec {
  const defaults = getDefaultFieldSpec(spec.field, schemaMap);
  return {
    ...defaults,
    ...spec,
    // Only apply default width if user hasn't set one
    width: spec.width ?? defaults.width,
  };
}

/** Convert between string[] and FieldSpec[] — applies smart defaults */
export const toFieldSpecs = (fields: (string | FieldSpec)[], schemaMap?: SchemaFormatMap): FieldSpec[] =>
  fields.map((f) => typeof f === 'string'
    ? applyFieldDefaults({ field: f, visible: true }, schemaMap)
    : applyFieldDefaults(f, schemaMap));

export const toFieldNames = (specs: (string | FieldSpec)[]): string[] =>
  specs.map((f) => typeof f === 'string' ? f : f.field);

export const toFieldWidths = (specs: FieldSpec[]): Record<string, number> => {
  const w: Record<string, number> = {};
  specs.forEach((s) => { if (s.width) w[s.field] = s.width; });
  return w;
};

export type NamedView = {
  name: string;
  list: (string | FieldSpec)[];
  detail: (string | FieldSpec)[];
  listWidths?: Record<string, number>;  // prefer FieldSpec.width
};

export type FieldGroup = {
  key: string;
  label: string;
  fields: string[];
};

export type WorkbenchFieldsSetting = {
  list: (string | FieldSpec)[];
  detail: (string | FieldSpec)[];
  related?: string[];   // FK model names shown as panels in detail view
  views?: NamedView[];
};

export type SortSpec = { field: string; direction: 'asc' | 'desc' } | null;

/**
 * Convert named layout format (config.layout on wc:model) to WorkbenchFieldsSetting.
 *
 * Named format (terms established 2026-08-18: list, detail, form, column):
 *   { active: {list: "bill_layout"}, list: { default: {columns: [...]} }, detail: {...}, form: {...} }
 * Old format has layout.list as a flat array:
 *   { list: [...], detail: [...], views: [...] }
 *
 * `named` is a list layout asked for by name (the URL's ?layout=): it is shown when the definition has it,
 * and the definition's own active layout otherwise.
 */
export function namedLayoutToWorkbench(layout: any, named?: string | null): WorkbenchFieldsSetting | null {
  if (!layout || typeof layout !== 'object') return null;

  // Flat format — layout.list is an array (or missing)
  if (!layout.list || Array.isArray(layout.list)) {
    return { list: layout.list || [], detail: layout.detail || [], views: layout.views || [] };
  }

  // Named format — layout.list is a dict of named layouts
  const active = layout.active || { list: 'default' };
  const namedList: Record<string, any> = layout.list || {};
  const activeName = named && namedList[named] ? named : active.list || 'default';
  const namedDetail: Record<string, any> = layout.detail || {};

  // Resolve active list layout
  const activeListLayout = namedList[activeName] || namedList['default'] || {};
  const activeDetailName = activeListLayout.detail || active.detail || 'default';
  const activeDetailLayout = namedDetail[activeDetailName] || namedDetail['default'] || {};

  // Convert all named list layouts to NamedView[] for the layout selector
  const views: NamedView[] = Object.entries(namedList).map(([name, nl]: [string, any]) => {
    const pairedDetailName = nl.detail || nl.dynamic || name || 'default';
    const pairedDetail = namedDetail[pairedDetailName] || namedDetail['default'] || {};
    return {
      name,
      list: nl.columns || [],
      detail: pairedDetail.fields || [],
      listWidths: {},
    };
  });

  return {
    list: activeListLayout.columns || [],
    detail: activeDetailLayout.fields || [],
    related: layout.related || [],
    views,
  };
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

const isObj = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);

const toRec = (v: unknown): WorkbenchRecord | null => (isObj(v) ? (v as WorkbenchRecord) : null);

const toRecList = (v: unknown): WorkbenchRecord[] =>
  Array.isArray(v) ? v.map(toRec).filter((r): r is WorkbenchRecord => r !== null) : [];

const fieldName = (f: unknown): string | null => {
  if (typeof f === 'string') return f;
  if (isObj(f) && typeof f['name'] === 'string') return f['name'] as string;
  return null;
};

export const numId = (v: unknown): number | null => {
  if (typeof v === 'number' && Number.isFinite(v)) return v;
  if (typeof v === 'string') { const n = Number(v); return Number.isFinite(n) ? n : null; }
  return null;
};

export const errMsg = (e: unknown, fb: string): string => {
  // The door's own sentence when it answered (a refused filter names the field), never the
  // transport's "Request failed with status code 400".
  if (isObj(e) && isObj(e['response'])) return refusedFrom(e, fb).message;
  if (e instanceof Error) return e.message;
  if (isObj(e) && typeof e['message'] === 'string') return e['message'] as string;
  return fb;
};

export const PAGE_SIZE = 50;

export interface ListQuery { model: string; isView: boolean; params: Record<string, unknown> }

/** Every record a list's query matches, not the page of them on screen. */
export const allListed = ({ model, isView, params }: ListQuery): Promise<any[]> => readEveryPage((page) => {
  const part = { ...params, ...page };
  return (isView
    ? getViewRows(Object.fromEntries(Object.entries(part).map(([k, v]) => [k, String(v)])))
    : getRecords(model, part)) as Promise<any>;
});

// ---------------------------------------------------------------------------
// Hook
// ---------------------------------------------------------------------------

/** A filter set as the server takes it: the `_period` signal becomes the period field's range. */
export function periodFilters(filters: Record<string, unknown>, periodField: string): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(filters)) {
    if (k !== '_period') { out[k] = v; continue; }
    const range = (v || {}) as { gte?: number; lte?: number };
    if (range.gte != null) out[`${periodField}__gte`] = range.gte;
    if (range.lte != null) out[`${periodField}__lte`] = range.lte;
  }
  return out;
}

/** A registered database view's rows. A refusal (a filter the view cannot apply) is thrown with the
 *  server's reason: an empty list would say there are no such rows. */
export async function getViewRows(params: Record<string, string>): Promise<any> {
  const res = await apiClient.get(`/wcapi/_view/?${new URLSearchParams(params)}`, { validateStatus: (s) => s !== 401 });
  const json = res.data;
  if (res.status < 200 || res.status >= 300) throw new Error(json?.message || json?.error?.details || `the view answered ${res.status}`);
  return json.data;
}

/** The columns a list can be sorted by, from the model's own fields: the server orders by a
 *  column of the table (a link by either of its names) and refuses anything else by name, so a
 *  JSON envelope, a leaf inside one and a calculated column offer no sort. */
export function sortableColumns(fields: unknown): Set<string> {
  const out = new Set<string>();
  if (!Array.isArray(fields)) return out;
  for (const f of fields) {
    if (!isObj(f) || typeof f['name'] !== 'string' || f['calculated']) continue;
    const type = String(f['type'] || '');
    if (type === 'JSONField' || type === 'Calculated') continue;
    out.add(f['name']);
    if (type === 'ForeignKey' || type === 'OneToOneField') out.add(`${f['name']}_id`);
  }
  return out;
}

/** The columns a filter can be typed under: a column of the table (a link by either of its names),
 *  anything inside one (a JSON leaf is filtered by its path), and a computed value the model says
 *  it filters on one of its columns (filters_as: a party's display_name is its company). The
 *  server refuses a filter on anything else by name, so no box is offered there. */
export function filterableColumns(fields: unknown, filtersAs?: unknown): (field: string) => boolean {
  const roots = new Set<string>(isObj(filtersAs) ? Object.keys(filtersAs) : []);
  if (Array.isArray(fields)) {
    for (const f of fields) {
      if (!isObj(f) || typeof f['name'] !== 'string' || f['calculated'] || f['type'] === 'Calculated') continue;
      roots.add(f['name']);
      if (f['type'] === 'ForeignKey' || f['type'] === 'OneToOneField') roots.add(`${f['name']}_id`);
    }
  }
  return (field: string) => roots.has(field.split(/[.[]/)[0]);
}

/** What is typed under the list's column headers, as the server takes it: one flat parameter per
 *  column. Text matches anywhere in the value; a picked option matches exactly. A leaf of an
 *  envelope (company.name, emails[0].email) is named by its key path. */
export function columnFilterParams(
  filters: Record<string, string>,
  behaviors: Record<string, { type?: string; options?: unknown }>,
): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [field, value] of Object.entries(filters)) {
    if (!value.trim()) continue;
    const path = field.replace(/\[(\d+)\]/g, '.$1').replace(/\./g, '__');
    const picked = behaviors[field]?.type === 'select' && !!behaviors[field]?.options;
    out[`${path}__${picked ? 'exact' : 'icontains'}`] = value.trim();
  }
  return out;
}

/** The filters a link puts in the list's address: a field with a lookup (dt_created__gte), and held_count, the
 *  server's own word for the rows a planned or no-journal count counted (held_counts.py). */
export function addressFilters(search: string): Record<string, string> {
  return Object.fromEntries([...new URLSearchParams(search)].filter(([k]) => k.includes('__') || k === 'held_count'));
}

/** What a person is told when a save is asked for while the list shows the layout its link named. */
export function urlLayoutSaveRefusal(name: string): string {
  return `Not saved: this list shows the layout "${name}" its link named, and a change made here would `
    + 'replace the list everyone starts from. Open the list without layout= in the address to change or save layouts.';
}

export function useDataBrowser(isAuthenticated: boolean, defaultModel?: string, extraFilters?: Record<string, unknown>) {
  const authUser = useSelector((s: RootState) => s.auth?.user);
  const dispatch = useDispatch();
  const isSuperuser = !!(authUser?.is_superuser);
  const { mayView } = useMayView();
  const [searchParams, setSearchParams] = useSearchParams();
  const routeParams = useParams<{ model?: string }>();
  const navigate = useNavigate();
  const previousModelParam = useRef<string | null>(null);
  // When the user explicitly picks a model, the toolbar owns that choice.
  // URL sync must not override it — the toolbar is independent of the console.
  const userSelectedModelRef = useRef(false);

  // PJPV schema metadata — loaded once per session, provides authoritative
  // field formats (currency, percent, etc.) from Pydantic schemas.
  // Empty {} while loading — callers fall through to name-guessing.
  const schemaFormats = useSchemaFormats();

  // Determine if this DataBrowser instance is in the active window.
  // Inactive windows should not react to URL changes or fire API calls.
  const windowPath = useWindowPath();
  const wmCtx = useWindowManagerSafe();
  const activePath = wmCtx?.activePath ?? null;
  const isActiveWindow = !windowPath || !activePath || windowPath.split('?')[0] === activePath.split('?')[0];

  // Capture URL filter params on mount (e.g. dt_created__gte from dashboard links)
  const urlFiltersRef = useRef<Record<string, string> | null>(null);
  if (urlFiltersRef.current === null) {
    urlFiltersRef.current = addressFilters(window.location.search);
  }

  // A list layout named in the URL (?layout=cleanup), read at mount for the model the URL names. It is
  // shown and never saved: persistSetting writes the model's default list for everyone, and a link
  // must not rewrite that (shownUrlLayout holds the model while the named layout is on screen). A save
  // asked for meanwhile is refused out loud (layoutSaveRefused), never dropped.
  const urlLayoutRef = useRef<{ model: string; name: string } | null | undefined>(undefined);
  const shownUrlLayout = useRef<string | null>(null);

  // The field From/To filters for this model (its definition's config.period_field).
  const [periodField, setPeriodField] = useState('dt_created');

  // Stable key for extraFilters to avoid infinite re-fetch
  const extraFiltersKey = useMemo(() => extraFilters ? JSON.stringify(extraFilters) : '', [extraFilters]);

  // --- Model list ---
  const [modelNames, setModelNames] = useState<string[]>([]);
  const [loadingModels, setLoadingModels] = useState(false);
  const [modelsError, setModelsError] = useState<string | null>(null);
  const [selectedModel, setSelectedModel] = useState('');

  // --- Records ---
  const [records, setRecords] = useState<WorkbenchRecord[]>([]);
  const [recordsLoading, setRecordsLoading] = useState(false);
  const [recordsError, setRecordsError] = useState<string | null>(null);
  const [totalRecords, setTotalRecords] = useState(0);
  /** What the rows on screen were asked for, without the page: a report asks it again for every page. */
  const listQueryRef = useRef<ListQuery | null>(null);
  const [page, setPage] = useState(0);
  // The list's column filters, with the model they were typed for: another model's list ignores them.
  const [columnFilters, setColumnFilters] = useState<{ model: string; params: Record<string, string> } | null>(null);
  const [searchTerm, setSearchTerm] = useState('');
  const [activeSearch, setActiveSearch] = useState('');
  const searchTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [sort, setSort] = useState<SortSpec>(null);

  // --- Selection & detail ---
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [selectedRecord, setSelectedRecord] = useState<WorkbenchRecord | null>(null);
  // The record as the server gave it: an update sends only what differs from this.
  const loadedRecordRef = useRef<WorkbenchRecord | null>(null);
  const [isDirty, setIsDirty] = useState(false);

  // --- Subset filtering ---
  const [selectedRowIds, setSelectedRowIds] = useState<Set<number>>(new Set());
  const [subsetMode, setSubsetMode] = useState<'all' | 'show' | 'omit'>('all');

  // --- Fields ---
  const [allFields, setAllFields] = useState<string[]>([]);
  const [workbenchSetting, setWorkbenchSetting] = useState<WorkbenchFieldsSetting | null>(null);
  // Track the Setting record id so we don't re-query on every save
  const [workbenchSettingId, setWorkbenchSettingId] = useState<number | null>(null);
  const workbenchSettingIdMap = useRef<Record<string, number>>({});

  // --- Named layouts ---
  const [activeViewName, setActiveViewName] = useState<string | null>(null);

  // --- Column state ---
  const [colWidths, setColWidths] = useState<Record<string, number>>({});

  // --- Field behaviors ---
  const [fieldBehaviors, setFieldBehaviors] = useState<Record<string, any>>({});
  const [modelFormatting, setModelFormatting] = useState<Formatting>(SHIPPED_FORMATTING);
  // Calculated fields (the model's config.calculated): the server works them out; the list shows
  // them italic and never edits them.
  const [calculatedFields, setCalculatedFields] = useState<Record<string, unknown>>({});
  /** null: a view, whose own query sorts by any of its columns. */
  const [sortable, setSortable] = useState<Set<string> | null>(null);
  const [filterable, setFilterable] = useState<((field: string) => boolean) | null>(null);
  /** The model's own columns; null for a view, and until the model is read. */
  const [ownColumn, setOwnColumn] = useState<((field: string) => boolean) | null>(null);
  const listBehaviors = useMemo(() => {
    const names = Object.keys(calculatedFields);
    if (!names.length) return fieldBehaviors;
    const out = { ...fieldBehaviors };
    names.forEach((n) => { out[n] = { type: 'number', ...(out[n] || {}), calculated: true }; });
    return out;
  }, [fieldBehaviors, calculatedFields]);
  const [detailRowSizes, setDetailRowSizes] = useState<Record<string, number>>({});
  const [leafDeclarations, setLeafDeclarations] = useState<Record<string, any>>({});

  // --- Field groups ---
  const [fieldGroups, setFieldGroups] = useState<FieldGroup[]>([]);
  const [defaultCollapsed, setDefaultCollapsed] = useState<string[]>([]);
  const [collapsedGroups, setCollapsedGroups] = useState<Record<string, string[]>>({});

  /** Which groups are currently collapsed for this model */
  const currentCollapsed = useMemo(() => {
    if (!selectedModel) return defaultCollapsed;
    return collapsedGroups[selectedModel] ?? defaultCollapsed;
  }, [selectedModel, collapsedGroups, defaultCollapsed]);

  /** Toggle a field group's collapsed state; persist to config.ui */
  const toggleFieldGroup = useCallback((groupKey: string) => {
    if (!selectedModel) return;
    const cur = collapsedGroups[selectedModel] ?? [...defaultCollapsed];
    const next = cur.includes(groupKey) ? cur.filter(k => k !== groupKey) : [...cur, groupKey];
    setCollapsedGroups(prev => ({ ...prev, [selectedModel]: next }));
    // Persist — fire and forget
    import('@/utils/contactUI').then(({ getUI, setUI }) => {
      const all = getUI<Record<string, string[]>>('detail.collapsed', {});
      setUI('detail.collapsed', { ...all, [selectedModel]: next });
    });
  }, [selectedModel, collapsedGroups, defaultCollapsed]);

  // Load user's saved collapse state from config.ui on model change
  useEffect(() => {
    if (!selectedModel) return;
    if (collapsedGroups[selectedModel] !== undefined) return; // already loaded
    import('@/utils/contactUI').then(({ getUI }) => {
      const all = getUI<Record<string, string[]>>('detail.collapsed', {});
      if (all[selectedModel]) {
        setCollapsedGroups(prev => ({ ...prev, [selectedModel]: all[selectedModel] }));
      }
    });
  }, [selectedModel]); // eslint-disable-line react-hooks/exhaustive-deps

  // ---------------------------------------------------------------------------
  // Derived
  // ---------------------------------------------------------------------------

  // Route param (/:model) takes priority, then search param (?model=X), then pathname
  // Exclude known route paths that are NOT model names (e.g. /databrowser, /admin-wb, /db)
  const ROUTE_PATHS = new Set(['browser', 'databrowser', 'admin-wb', 'db', 'dashboard', 'kanban', 'gantt', 'commerce', 'accounting', 'whitelist', 'json-viewer', 'json-tree', 'help', 'profile', 'training', 'docs', 'inventory-dashboard', 'cycle-count', 'administration', 'alice-dashboard', 'test-dashboard']);
  const rawPathname = window.location.pathname.split('/').filter(Boolean)[0] || '';
  const pathnameModel = ROUTE_PATHS.has(rawPathname) ? '' : rawPathname;
  const modelParam = routeParams.model || searchParams.get('model') || pathnameModel || defaultModel || '';
  if (urlLayoutRef.current === undefined) {
    const name = new URLSearchParams(window.location.search).get('layout');
    urlLayoutRef.current = name ? { model: modelParam, name } : null;
  }

  const modelLabel = useMemo(() => {
    if (!selectedModel) return 'Select model';
    const p = selectedModel.split('.');
    return p[p.length - 1] || selectedModel;
  }, [selectedModel]);

  // Raw field specs (may be strings or FieldSpec objects)
  const listFieldSpecs = useMemo((): FieldSpec[] => {
    // dt_created after the stored columns when they do not name it (Bill 2026-11-27, utils/baselineDate).
    if (workbenchSetting?.list?.length) return toFieldSpecs(workbenchSetting.list, schemaFormats);
    const fallback = allFields.filter((f) => f !== 'id' && f !== 'uuid' && f !== 'version' && f !== 'is_archived' && f !== 'security_level' && f !== 'search_vector' && f !== BASELINE_DATE).slice(0, 6);
    return toFieldSpecs(fallback.length ? fallback : ['ida'], schemaFormats);
  }, [workbenchSetting?.list, allFields, schemaFormats]);

  const detailFieldSpecs = useMemo((): FieldSpec[] => {
    if (workbenchSetting?.detail?.length) return toFieldSpecs(workbenchSetting.detail, schemaFormats);
    return toFieldSpecs(allFields, schemaFormats);
  }, [workbenchSetting?.detail, allFields, schemaFormats]);

  // String arrays for components that need just field names
  const visibleListFields = useMemo(() => toFieldNames(listFieldSpecs.filter(s => s.visible !== false)), [listFieldSpecs]);
  const visibleDetailFields = useMemo(() => toFieldNames(detailFieldSpecs.filter(s => s.visible !== false)), [detailFieldSpecs]);

  // Column widths derived from field specs
  const specWidths = useMemo(() => toFieldWidths(listFieldSpecs), [listFieldSpecs]);

  const savedViews = useMemo(() => workbenchSetting?.views || [], [workbenchSetting?.views]);

  const totalPages = Math.max(1, Math.ceil(totalRecords / PAGE_SIZE));

  const displayRecords = useMemo(() => {
    if (subsetMode === 'show') return records.filter((r) => selectedRowIds.has(numId(r.id) ?? -1));
    if (subsetMode === 'omit') return records.filter((r) => !selectedRowIds.has(numId(r.id) ?? -1));
    return records;
  }, [records, subsetMode, selectedRowIds]);

  // ---------------------------------------------------------------------------
  // Model selection
  // ---------------------------------------------------------------------------

  const fetchingRef = useRef(false);
  const modelChangeRef = useRef(0); // monotonic counter to cancel stale fetches

  const instanceId = useRef(Math.random().toString(36).slice(2, 6));

  const handleSelectModel = useCallback((name: string) => {
    console.log('[DB]', instanceId.current, 'handleSelectModel', name);
    userSelectedModelRef.current = true;
    // Increment change counter — any in-flight fetch for old model will be discarded
    modelChangeRef.current += 1;
    fetchingRef.current = false;
    // Clear ALL state from previous model
    setRecords([]);
    setTotalRecords(0);
    setAllFields([]);
    setFieldBehaviors({});
    setWorkbenchSetting(null);
    setSelectedId(null);
    setSelectedRecord(null);
    setSelectedRowIds(new Set());
    setActiveViewName(null);
    setColWidths({});
    setPage(0);
    setActiveSearch(''); setSearchTerm('');
    setSort(null);
    setSubsetMode('all');
    setRecordsLoading(false);
    setRecordsError(null);
    // Set new model — this triggers the fetchRecords useEffect via dep change
    setSelectedModel(name);
    // On a /:model route, navigate to /<newModel> and update the window's
    // path so that activateWindow (fired on every mouseDown in the chrome)
    // does not revert the URL to the old model.
    if (routeParams.model) {
      const oldPath = `/${routeParams.model}`;
      const newPath = `/${name}`;
      navigate(newPath, { replace: true });
      if (wmCtx?.updateWindowPath) wmCtx.updateWindowPath(oldPath, newPath, name);
    } else {
      // /browser or /databrowser — track model in search params.
      // Also update the window path so activateWindow preserves the param.
      const next = new URLSearchParams(searchParams);
      next.set('model', name);
      setSearchParams(next, { replace: true });
      const base = window.location.pathname;
      if (windowPath && wmCtx?.updateWindowPath) {
        wmCtx.updateWindowPath(windowPath, `${base}?model=${name}`, name);
      }
    }
    previousModelParam.current = name;
  }, [searchParams, setSearchParams, routeParams.model, navigate, wmCtx, windowPath]);

  // Sync model FROM URL param — initial load and browser back/forward ONLY.
  // Once the user explicitly picks a model (userSelectedModelRef), this effect
  // must not override their choice.  The toolbar is independent of the console.
  useEffect(() => {
    if (!isActiveWindow) return;
    if (!modelNames.length) return;
    // User explicitly selected — toolbar owns the model, URL does not override
    if (userSelectedModelRef.current) return;
    // URL param present and different from what we currently show
    if (modelParam && modelNames.includes(modelParam) && modelParam !== selectedModel) {
      if (modelParam !== previousModelParam.current) {
        console.log('[DB] URL sync: switching to', modelParam);
        previousModelParam.current = modelParam;
        setSelectedModel(modelParam);
        return;
      }
    }
    // No model selected yet and no URL param — default to first model
    if (!selectedModel && !modelParam) {
      console.log('[DB] URL sync: no model, defaulting to', modelNames[0]);
      setSelectedModel(modelNames[0]);
      previousModelParam.current = modelNames[0];
    }
  }, [modelNames, modelParam, selectedModel, isActiveWindow]);

  // ---------------------------------------------------------------------------
  // Load models
  // ---------------------------------------------------------------------------

  useEffect(() => {
    if (!isAuthenticated) return;
    (async () => {
      try {
        setLoadingModels(true); setModelsError(null);
        const data = await getModelNames();
        const dbModelNames = (Array.isArray(data.model_names) ? data.model_names : []).slice();
        // The database views this installation has are listed with the models.
        const views = data.views ?? {};
        for (const vName of Object.keys(views)) {
          if (!dbModelNames.includes(vName)) dbModelNames.unshift(vName);
        }
        (window as any).__WC_VIEW_CONFIGS = views;
        setModelNames(dbModelNames.sort((a, b) => a.localeCompare(b)));
      } catch (e) { setModelsError(errMsg(e, 'Failed to load models')); }
      finally { setLoadingModels(false); }
    })();
  }, [isAuthenticated]);

  // ---------------------------------------------------------------------------
  // Fetch records
  // ---------------------------------------------------------------------------

  const fetchRecords = useCallback(async () => {
    if (!isActiveWindow) return; // inactive windows don't fetch
    if (!selectedModel || (modelNames.length && !modelNames.includes(selectedModel))) return;
    const fetchId = modelChangeRef.current;
    console.log('[DB]', instanceId.current, 'fetchRecords', selectedModel, 'fetchId=', fetchId);
    fetchingRef.current = true;
    try {
      setRecordsLoading(true); setRecordsError(null);

      // Check if this is a PostgreSQL VIEW (not a Django model)
      const viewConfigs = (window as any).__WC_VIEW_CONFIGS || {};
      const isView = !!viewConfigs[selectedModel];

      let fields: string[] = [];
      let resultList: any[] = [];
      let resultTotal = 0;

      if (isView) {
        // VIEW path — query /wcapi/_view/ with raw SQL
        const viewConfig = viewConfigs[selectedModel];
        fields = (viewConfig.columns || []).map((c: any) => c.field || c);
        setAllFields(fields);
        setSortable(null);
        setFilterable(null);
        setOwnColumn(null);
        dbLog('fetchRecords:view', { view: selectedModel, fieldCount: fields.length });

        const params: Record<string, string> = {
          view: selectedModel,
          limit: String(PAGE_SIZE),
          offset: String(page * PAGE_SIZE),
        };
        if (activeSearch.trim().length >= 3) params.keyword = activeSearch.trim();
        if (sort) {
          params.sort = sort.field;
          params.dir = sort.direction === 'desc' ? 'desc' : 'asc';
        }
        const urlFilters = urlFiltersRef.current;
        if (urlFilters) {
          for (const [k, v] of Object.entries(urlFilters)) {
            if (!params[k]) params[k] = String(v);
          }
        }
        if (extraFilters) {
          for (const [k, v] of Object.entries(periodFilters(extraFilters, 'dt_created'))) {
            if (v !== undefined && v !== null && v !== '') params[k] = String(v);
          }
        }

        if (columnFilters?.model === selectedModel) Object.assign(params, columnFilters.params);

        listQueryRef.current = { model: selectedModel, isView, params };
        const payload = await getViewRows(params);
        if (modelChangeRef.current !== fetchId) { dbLog('fetchRecords:stale (model changed)'); return; }

        resultList = toRecList(payload?.results);
        resultTotal = typeof payload?.total === 'number' ? payload.total : resultList.length;

      } else {
        // Standard model path — Django ORM via getRecords
        const md = await getModelDetail(selectedModel) as { model?: { fields?: unknown; filters_as?: unknown } };
        if (modelChangeRef.current !== fetchId) { dbLog('fetchRecords:stale (model changed)'); return; }

        const declared = (md?.model as { period_field?: string } | undefined)?.period_field || 'dt_created';
        setPeriodField(declared);
        const rf = md?.model?.fields;
        if (Array.isArray(rf)) fields = rf.map(fieldName).filter((n): n is string => !!n);
        else if (isObj(rf)) fields = Object.keys(rf);
        setAllFields(fields);
        setSortable(sortableColumns(rf));
        setFilterable(() => filterableColumns(rf, md?.model?.filters_as));
        setOwnColumn(() => (Array.isArray(rf) ? filterableColumns(rf) : null));          // without the computed names
        setCalculatedFields(Array.isArray(rf)
          ? Object.fromEntries(rf.filter((f: any) => f?.calculated).map((f: any) => [f.name, f.calculated]))
          : {});
        dbLog('fetchRecords:fields', { model: selectedModel, fieldCount: fields.length, fields: fields.slice(0, 10) });

        const params: Record<string, unknown> = { limit: PAGE_SIZE, offset: page * PAGE_SIZE };
        if (activeSearch.trim().length >= 3) params.keyword = activeSearch.trim();
        if (sort) params.ordering = sort.direction === 'desc' ? `-${sort.field}` : sort.field;
        const urlFilters = urlFiltersRef.current;
        if (urlFilters) {
          for (const [k, v] of Object.entries(urlFilters)) {
            if (!params[k]) params[k] = v;
          }
        }
        if (extraFilters) {
          for (const [k, v] of Object.entries(periodFilters(extraFilters, declared))) {
            if (v !== undefined && v !== null && v !== '') params[k] = v;
          }
        }
        if (columnFilters?.model === selectedModel) Object.assign(params, columnFilters.params);

        listQueryRef.current = { model: selectedModel, isView, params };
        const list = await getRecords(selectedModel, params) as { results?: unknown; total?: number };
        if (modelChangeRef.current !== fetchId) { dbLog('fetchRecords:stale (model changed)'); return; }

        resultList = toRecList(list?.results);
        resultTotal = typeof list?.total === 'number' ? list.total : resultList.length;
      }
      console.log('[DB]', instanceId.current, 'setRecords', selectedModel, resultTotal, 'records, fetchId=', fetchId);
      setRecords(resultList);
      setTotalRecords(resultTotal);

      // Log search to Alice for pattern detection (fire and forget)
      if (activeSearch.trim()) {
        import('@/api/wcapi').then(({ manageAction }) => {
          manageAction('log_user_search', { model: selectedModel, search_term: activeSearch.trim(), result_count: resultTotal }).catch(() => {});
        }).catch(() => {});
      }

      // Load workbench setting from wc:model config.layout (single source of truth)
      let ws: WorkbenchFieldsSetting | null = null;
      let wsId: number | null = null;
      try {
        const modelRes = await getRecords('setting', { parent_model: selectedModel, purpose: 'wc:model', limit: 1 }) as any;
        if (modelChangeRef.current !== fetchId) return;
        const company = await companyFormatting();
        if (modelChangeRef.current !== fetchId) return;
        const modelRec = (modelRes?.results || [])[0];
        setModelFormatting(formattingOf(modelRec?.config, company));
        wsId = modelRec?.id ?? null;
        const layout = modelRec?.config?.layout;
        const asked = urlLayoutRef.current?.model === selectedModel ? urlLayoutRef.current.name : null;
        const named = asked && layout?.list && !Array.isArray(layout.list) && layout.list[asked] ? asked : null;
        shownUrlLayout.current = named ? selectedModel : null;
        if (layout) {
          const converted = namedLayoutToWorkbench(layout, named);
          if (converted && (converted.list?.length || converted.detail?.length)) {
            ws = converted;
          }
        }
      } catch { /* use null */ }
      setWorkbenchSetting(ws);
      setWorkbenchSettingId(wsId);
      if (wsId && selectedModel) workbenchSettingIdMap.current[selectedModel] = wsId;
      dbLog('fetchRecords:workbenchSetting', { model: selectedModel, settingId: wsId, list: Array.isArray(ws?.list) ? ws.list.slice(0, 8) : ws?.list, detail: Array.isArray(ws?.detail) ? ws.detail.slice(0, 8) : ws?.detail, views: ws?.views?.length });

      // Load field behaviors from wc:model (consolidated)
      try {
        const faRes = await getRecords('setting', { parent_model: selectedModel, purpose: 'wc:model' }) as any;
        if (modelChangeRef.current !== fetchId) return;
        const faRec = (faRes?.results || [])[0];
        const behaviors = fieldBehaviorsOf(faRec?.config);

        // Dynamic assigned_to select for action model — three-tier fallback
        if (selectedModel === 'action' && behaviors.assigned_to) {
          const settingAssignTo = faRec?.prefs?.assigned_to;
          let assignOptions: { label: string; value: string }[] = [];

          // Tier 1: try active project — refs.links (full roster) then prefs.assign_to (curated).
          // A login that does not view projects (a rep) is not sent to ask: the server would refuse it.
          try {
            const projRes = !mayView('project') ? null : await getRecords('project', {
              status__in: 'open,in-progress',
              order_by: '-dt_modified',
              limit: 1,
            }) as any;
            const proj = (projRes?.results || [])[0];

            // Tier 1a: flatten refs.links — vendor, customer, contact, manufacturer
            const links = proj?.refs?.links || {};
            const roster: { id?: number; name?: string; role?: string }[] = [];
            for (const linkType of ['contact', 'vendor', 'customer', 'manufacturer']) {
              const arr = links[linkType];
              if (Array.isArray(arr)) {
                arr.forEach((c: any) => {
                  if (c.id || c.name) roster.push({ id: c.id, name: c.name || c.label, role: linkType });
                });
              }
            }
            if (roster.length > 0) {
              // Deduplicate by id
              const seen = new Set<number>();
              assignOptions = roster.filter(r => { if (!r.id || seen.has(r.id)) return false; seen.add(r.id); return true; })
                .map(r => ({
                  label: `${r.name}${r.role && r.role !== 'contact' ? ` (${r.role})` : ''}`,
                  value: JSON.stringify({ id: r.id, name: r.name, role: r.role }),
                }));
            }

            // Tier 1b: curated prefs.assign_to overrides refs if present
            const projAssignTo = proj?.prefs?.assigned_to;
            if (Array.isArray(projAssignTo) && projAssignTo.length > 0) {
              assignOptions = projAssignTo.map((p: any) => ({
                label: p.name || p.label || `Contact ${p.id}`,
                value: JSON.stringify({ id: p.id, name: p.name || p.label, role: p.role }),
              }));
            }
          } catch { /* project fetch failed — fall through */ }

          // Tier 2: setting.prefs.assign_to
          if (assignOptions.length === 0 && Array.isArray(settingAssignTo) && settingAssignTo.length > 0) {
            assignOptions = settingAssignTo.map((p: any) => ({
              label: p.name || p.label || `Contact ${p.id}`,
              value: JSON.stringify({ id: p.id, name: p.name || p.label }),
            }));
          }

          // Tier 3: hardcoded crew seed
          if (assignOptions.length === 0) {
            assignOptions = [
              { label: 'Bill James', value: 'Bill James' },
              { label: 'Claude Code', value: 'Claude Code' },
              { label: 'Allie', value: 'Allie' },
              { label: 'Alice', value: 'Alice' },
              { label: 'Noelle', value: 'Noelle' },
              { label: 'Nora', value: 'Nora' },
            ];
          }

          // renderField extracts [0] from {"en":"name"} before the widget sees it,
          // so option values must be plain strings matching the extracted value
          assignOptions = assignOptions.map(o => {
            try {
              const parsed = JSON.parse(o.value);
              const name = parsed.en || parsed.name || parsed.label || o.label;
              return { label: o.label, value: name };
            } catch { return o; }
          });

          behaviors.assigned_to = {
            ...behaviors.assigned_to,
            type: 'select',
            source: 'inline',
            options: assignOptions,
            allow_custom: true,
          };
        }
        setFieldBehaviors(behaviors);
        setFieldGroups(faRec?.config?.field_groups || []);
        setDefaultCollapsed(faRec?.config?.default_collapsed || []);

        // Build leaves from behaviors — the behavior type IS the leaf declaration
        const computedLeaves: Record<string, any> = {};
        for (const [field, beh] of Object.entries(behaviors)) {
          const b = beh as any;
          if (b.type === 'i18n') computedLeaves[field] = { type: 'i18n', extract: '[0]' };
          else if (b.type === 'json-tree') computedLeaves[field] = { type: 'envelope' };
          else if (b.type === 'json') computedLeaves[field] = { type: 'json' };
        }
        setLeafDeclarations(computedLeaves);
      } catch { setFieldBehaviors({}); setFieldGroups([]); setDefaultCollapsed([]); setLeafDeclarations({}); }
    } catch (e) {
      if (modelChangeRef.current !== fetchId) return; // don't show error for stale fetch
      const msg = errMsg(e, 'Failed to load records');
      setRecordsError(msg);
      dbLog.error('fetchRecords:failed', { model: selectedModel, error: msg });
    }
    finally { setRecordsLoading(false); fetchingRef.current = false; }
  }, [selectedModel, modelNames, page, activeSearch, sort, isActiveWindow, extraFiltersKey, columnFilters]);
  // NOTE: workbenchSettingsMap intentionally excluded — it changes when layouts are saved,
  // which would cause infinite re-fetch. We read it inside fetchRecords via closure.

  useEffect(() => { fetchRecords(); }, [fetchRecords]);

  // Reload behaviors when admin saves an override via BehaviorOverrideDialog
  useEffect(() => {
    const handler = () => fetchRecords();
    window.addEventListener('wc:reload-behaviors', handler);
    return () => window.removeEventListener('wc:reload-behaviors', handler);
  }, [fetchRecords]);

  // Auto-select a record: ?id= in the URL (a parade stop, a link), else sessionStorage (set by
  // MacTopBar double-click, spawn links, etc.)
  const autoSelectDone = useRef(false);
  // Read at mount: the model route rewrites the URL before the records arrive.
  const urlIdRef = useRef(new URLSearchParams(window.location.search).get('id'));
  useEffect(() => {
    if (autoSelectDone.current || !records.length || !isActiveWindow) return;
    const stored = urlIdRef.current ?? sessionStorage.getItem('db_auto_select');
    if (stored) {
      sessionStorage.removeItem('db_auto_select');
      const id = parseInt(stored, 10);
      if (!isNaN(id)) { setSelectedId(id); autoSelectDone.current = true; }
    }
  }, [records, isActiveWindow]);

  // Debounced search
  useEffect(() => {
    if (searchTimerRef.current) clearTimeout(searchTimerRef.current);
    searchTimerRef.current = setTimeout(() => { setActiveSearch(searchTerm); setPage(0); }, 400);
    return () => { if (searchTimerRef.current) clearTimeout(searchTimerRef.current); };
  }, [searchTerm]);

  // Load detail + broadcast selection to other windows (JSON Viewer, spawn windows)
  useEffect(() => {
    if (!selectedModel || selectedId == null) return;
    (async () => {
      // VIEW: resolve source_model + source_id from the row, fetch the real record
      const viewConfigs = (window as any).__WC_VIEW_CONFIGS || {};
      const isView = !!viewConfigs[selectedModel];
      let fetchModel = selectedModel;
      let fetchId = selectedId;

      if (isView) {
        const row = records.find((r: any) => numId(r.id) === selectedId);
        if (row?.source_model && row?.source_id) {
          fetchModel = String(row.source_model);
          fetchId = Number(row.source_id);
        }
      }

      const d = await getRecord(fetchModel, fetchId) as { record?: unknown };
      const rec = toRec(d?.record);
      // For VIEWs, tag the record with its source so the detail pane knows
      if (isView && rec) {
        (rec as any)._viewSource = true;
        (rec as any)._sourceModel = fetchModel;
        (rec as any)._sourceId = fetchId;
      }
      loadedRecordRef.current = rec;
      setSelectedRecord(rec);
      setIsDirty(false);
      // Notify other windows
      import('@/utils/windowChannel').then(({ windowChannel }) => {
        windowChannel.send({ type: 'record-selected', model: fetchModel, id: fetchId });
      }).catch(() => {});
    })();
  }, [selectedModel, selectedId]); // eslint-disable-line react-hooks/exhaustive-deps

  // ---------------------------------------------------------------------------
  // Field operations
  // ---------------------------------------------------------------------------

  const updateField = useCallback((f: string, v: unknown) => { setSelectedRecord((p) => p ? { ...p, [f]: v } : p); setIsDirty(true); }, []);
  /** The field grid's Discard: the record as the server gave it, without the unsaved edits. */
  const discardRecordEdits = useCallback(() => {
    setSelectedRecord((p) => p && loadedRecordRef.current);
    setIsDirty(false); setValidationErrors({});
  }, []);

  /** True, with the reason on screen, when `model` shows the layout its link named: nothing is saved then. */
  const layoutSaveRefused = useCallback((model: string): boolean => {
    if (shownUrlLayout.current !== model) return false;
    dispatch(showToast({ type: 'error', message: urlLayoutSaveRefusal(urlLayoutRef.current?.name || '') }));
    return true;
  }, [dispatch]);

  const persistSetting = useCallback(async (model: string, next: WorkbenchFieldsSetting) => {
    // The list on screen is the one the URL named: a column moved here is not the model's default.
    if (layoutSaveRefused(model)) return;
    const settingId = workbenchSettingIdMap.current[model];
    const listPreview = (next.list || []).slice(0, 4).map(f => typeof f === 'string' ? f : f.field);
    console.log('[DB] persistSetting', model, 'settingId:', settingId, 'list:', listPreview, 'views:', (next.views || []).map(v => v.name));
    const { saveRecord } = await import('@/api/wcapi');

    const maxRetries = 5;
    const retryDelay = 1500; // ms

    for (let attempt = 1; attempt <= maxRetries; attempt++) {
      try {
        if (settingId) {
          // Surgical update: write to config.db.* AND config.layout.* paths
          // config.db is the DataBrowser working copy; config.layout is the
          // authoritative source read by detail/list renderers on reload.
          const ops: Record<string, any> = {
            id: settingId,
            'config.db.list': { mode: 'update', value: next.list || [] },
            'config.db.detail': { mode: 'update', value: next.detail || [] },
            'config.db.related': { mode: 'update', value: next.related || [] },
          };
          // Sync to config.layout (the default for all users) — superuser only.
          // Non-superusers save to config.db.views (personal named layouts).
          if (isSuperuser) {
            if (next.detail?.length) {
              const detailFieldNames = (next.detail as any[]).map(
                (f: any) => typeof f === 'string' ? f : f.field
              );
              ops['config.layout.detail.default.fields'] = { mode: 'update', value: detailFieldNames };
            }
            if (next.list?.length) {
              const listSpecs = (next.list as any[]).map((f: any) => {
                if (typeof f === 'string') return { field: f, label: f, width: 100, visible: true };
                return { field: f.field, label: f.label || f.field, width: f.width || 100, visible: f.visible !== false };
              });
              ops['config.layout.list.default.columns'] = { mode: 'update', value: listSpecs };
            }
          }
          // The named views, whole: `next` holds the full list. One upsert per view wrote
          // every view to the same key, so only the last was saved — and a removed view
          // was never removed (wc3, 2026-10-24).
          ops['config.db.views'] = { mode: 'update', value: (next.views || []).filter(v => v.name) };
          await saveRecord('setting', ops);
        } else {
          console.warn('[DB] No wc:model Setting found for', model, '— cannot save layout');
        }
        console.log('[DB] persistSetting saved:', settingId || 'new');
        return; // success
      } catch (e: any) {
        const msg = e?.response?.data?.message || e?.message || '';
        const isLocked = msg.toLowerCase().includes('locked') ||
          e?.response?.data?.error?.code === 'record_locked' ||
          e?.response?.status === 423;

        if (isLocked && attempt < maxRetries) {
          console.warn(`[DB] Setting #${settingId} locked, retry ${attempt}/${maxRetries} in ${retryDelay}ms`);
          await new Promise(r => setTimeout(r, retryDelay));
          continue;
        }

        if (isLocked) {
          console.error(`[DB] Setting #${settingId} locked after ${maxRetries} retries — changes not saved`);
          alert(`Layout changes could not be saved — the Setting record (#${settingId}) is locked by another process. Your changes are visible but will not persist on reload. Try again in a moment.`);
        } else {
          console.error('[DB] Save layout failed:', model, e);
        }
        return;
      }
    }
  }, [isSuperuser, layoutSaveRefused]);

  const toggleField = useCallback(async (kind: 'list' | 'detail', field: string) => {
    if (!selectedModel) return;
    const cur = workbenchSetting ?? { list: [], detail: [] };
    const base: (string | FieldSpec)[] = cur[kind]?.length ? cur[kind] : (kind === 'list' ? visibleListFields : allFields);
    const nameOf = (f: string | FieldSpec) => (typeof f === 'string' ? f : f.field);
    const updated = base.some((f) => nameOf(f) === field) ? base.filter((f) => nameOf(f) !== field) : [...base, field];
    const next: WorkbenchFieldsSetting = { ...cur, [kind]: updated };
    setWorkbenchSetting(next);
    await persistSetting(selectedModel, next);
  }, [selectedModel, workbenchSetting, visibleListFields, allFields, persistSetting]);

  const bulkSetFields = useCallback(async (kind: 'list' | 'detail', mode: 'all' | 'clear') => {
    if (!selectedModel) return;
    const cur = workbenchSetting ?? { list: [], detail: [] };
    const next: WorkbenchFieldsSetting = { ...cur, [kind]: mode === 'all' ? allFields : [] };
    setWorkbenchSetting(next);
    await persistSetting(selectedModel, next);
  }, [selectedModel, workbenchSetting, allFields, persistSetting]);

  // Sort
  const canSort = useCallback((field: string) => !sortable || sortable.has(field), [sortable]);

  const canFilter = useCallback((field: string) => !filterable || filterable(field), [filterable]);

  /** Whether a save takes this field, so it is offered for typing. A computed name (a party's display_name) is no column:
   *  typed, the server refused the save and every other edit with it (live test 2027-01-01). */
  const canSave = useCallback((field: string) => savesField(selectedModel, field) && (!ownColumn || ownColumn(field)), [selectedModel, ownColumn]);

  const handleSort = useCallback((field: string) => {
    if (!canSort(field)) return;
    setSort((p) => {
      if (p?.field === field) return p.direction === 'asc' ? { field, direction: 'desc' } : null;
      return { field, direction: 'asc' };
    });
    setPage(0);
  }, [canSort]);

  // Column drag reorder
  const handleColumnDrop = useCallback((dragField: string, target: string) => {
    if (!dragField || dragField === target) return;
    const cur = workbenchSetting ?? { list: [], detail: [] };
    const list = [...(cur.list?.length ? cur.list : visibleListFields)];
    const fi = list.indexOf(dragField), ti = list.indexOf(target);
    if (fi < 0 || ti < 0) return;
    list.splice(fi, 1); list.splice(ti, 0, dragField);
    const next: WorkbenchFieldsSetting = { ...cur, list };
    setWorkbenchSetting(next);
    persistSetting(selectedModel, next);
  }, [workbenchSetting, visibleListFields, selectedModel, persistSetting]);

  // Column resize — with width tooltip
  const resizingRef = useRef<{ field: string; startX: number; startW: number } | null>(null);
  const resizeTooltipRef = useRef<HTMLDivElement | null>(null);

  const _showResizeTooltip = (x: number, y: number, width: number) => {
    if (!resizeTooltipRef.current) {
      const tip = document.createElement('div');
      tip.style.cssText = 'position:fixed;padding:2px 6px;background:#1e40af;color:#fff;font-size:11px;border-radius:3px;pointer-events:none;z-index:9999;font-family:monospace;white-space:nowrap;';
      document.body.appendChild(tip);
      resizeTooltipRef.current = tip;
    }
    resizeTooltipRef.current.textContent = `${width}px`;
    resizeTooltipRef.current.style.left = `${x + 12}px`;
    resizeTooltipRef.current.style.top = `${y - 8}px`;
  };

  const _hideResizeTooltip = () => {
    if (resizeTooltipRef.current) {
      resizeTooltipRef.current.remove();
      resizeTooltipRef.current = null;
    }
  };

  // Click on width badge to type a value directly
  const handleWidthClick = useCallback((field: string, anchor: HTMLElement) => {
    const currentW = colWidths[field] || 120;
    const rect = anchor.getBoundingClientRect();
    const input = document.createElement('input');
    input.type = 'number';
    input.min = '3';
    input.max = '800';
    input.value = String(currentW);
    input.style.cssText = `position:fixed;left:${rect.left}px;top:${rect.bottom + 2}px;width:60px;padding:2px 4px;font-size:11px;font-family:monospace;text-align:center;border:1px solid #1e40af;border-radius:3px;background:#1a1a2e;color:#fff;z-index:9999;outline:none;`;
    document.body.appendChild(input);
    input.focus();
    input.select();
    const commit = () => {
      const v = Math.max(3, parseInt(input.value) || currentW);
      setColWidths((p) => ({ ...p, [field]: v }));
      // Local only — user must click Save to persist
      input.remove();
    };
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') commit();
      if (e.key === 'Escape') input.remove();
    });
    input.addEventListener('blur', commit);
  }, [colWidths, selectedModel, workbenchSetting, persistSetting]);

  const handleResizeStart = useCallback((field: string, e: React.MouseEvent) => {
    e.preventDefault(); e.stopPropagation();
    // Use the actual rendered width of the th element, not the stored value
    const th = (e.target as HTMLElement).closest('th');
    const renderedW = th ? th.getBoundingClientRect().width : (colWidths[field] || 120);
    resizingRef.current = { field, startX: e.clientX, startW: Math.round(renderedW) };
    const onMove = (ev: MouseEvent) => {
      // Read the drag now: React runs the updater later, and by then mouseup may have cleared
      // the ref ("Cannot read properties of null (reading 'field')", 2026-11-28).
      const drag = resizingRef.current;
      if (!drag) return;
      const newW = Math.max(5, drag.startW + ev.clientX - drag.startX);
      setColWidths((p) => ({ ...p, [drag.field]: newW }));
      _showResizeTooltip(ev.clientX, ev.clientY, newW);
    };
    const onUp = () => {
      resizingRef.current = null;
      _hideResizeTooltip();
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
      // Width change is local only — user must click Save to persist
    };
    window.addEventListener('mousemove', onMove); window.addEventListener('mouseup', onUp);
  }, [colWidths, selectedModel, workbenchSetting, persistSetting]);

  // ---------------------------------------------------------------------------
  // Layouts
  // ---------------------------------------------------------------------------

  const saveView = useCallback(async (name: string, fields?: (string | FieldSpec)[], mode?: 'list' | 'detail', dialogWidths?: Record<string, number>) => {
    if (!selectedModel || !name.trim()) return;
    if (layoutSaveRefused(selectedModel)) return;     // before the screen claims a layout was saved
    if (PROTECTED_VIEWS.includes(name.trim().toLowerCase())) {
      alert(`"${name}" is a system layout and cannot be overwritten.`);
      return;
    }
    // Only superuser can overwrite "default" — it's the layout all users see
    if (name.trim().toLowerCase() === 'default' && !isSuperuser) {
      alert('Only administrators can overwrite the Default layout. Save with a different name.');
      return;
    }
    // Merge dialog widths (authoritative) with existing colWidths (fallback)
    const effectiveWidths = { ...colWidths, ...(dialogWidths || {}) };
    const cur = workbenchSetting ?? { list: [], detail: [] };
    const views = [...(cur.views || [])];
    const idx = views.findIndex((v) => v.name === name.trim());
    // Convert fields to FieldSpec objects, merge with effective widths
    const specs = fields ? toFieldSpecs(fields, schemaFormats).map(s => ({
      ...s,
      width: s.width || effectiveWidths[s.field] || undefined,
    })) : undefined;
    // Only update the side (list or detail) that changed — preserve the other
    const listSpecs = (mode === 'list' && specs) ? specs : cur.list || [];
    const detailSpecs = (mode === 'detail' && specs) ? specs : cur.detail || [];
    const view: NamedView = { name: name.trim(), list: listSpecs, detail: detailSpecs, listWidths: effectiveWidths };
    if (idx >= 0) views[idx] = view; else views.push(view);
    const next: WorkbenchFieldsSetting = { ...cur, list: listSpecs, detail: detailSpecs, views };
    setWorkbenchSetting(next);
    setActiveViewName(name.trim());
    await persistSetting(selectedModel, next);
  }, [selectedModel, workbenchSetting, colWidths, persistSetting, isSuperuser, schemaFormats, layoutSaveRefused]);

  const loadView = useCallback(async (v: NamedView) => {
    if (!selectedModel) return;
    const cur = workbenchSetting ?? { list: [], detail: [] };
    const next: WorkbenchFieldsSetting = { ...cur, list: v.list, detail: v.detail };
    setWorkbenchSetting(next);
    setColWidths(v.listWidths || {}); setActiveViewName(v.name);
    // Shown, not saved. Saving here wrote the view's columns over config.layout.list.default.columns,
    // the list every user of the model starts from, each time a superuser looked at a layout.
  }, [selectedModel, workbenchSetting]);

  // Reset layout — load the 'initial' or 'alice_guess' view as a baseline
  const resetLayout = useCallback(async () => {
    if (!selectedModel) return;
    if (!confirm('Reset to default layout? Your current layout will be replaced.')) return;
    const cur = workbenchSetting ?? { list: [], detail: [], views: [] };
    const views = cur.views || [];
    const initial = views.find((v) => v.name === 'default') || views.find((v) => v.name === 'initial') || views.find((v) => v.name === 'alice_guess');
    if (initial) {
      const next: WorkbenchFieldsSetting = { ...cur, list: initial.list, detail: initial.detail };
      setWorkbenchSetting(next);
      setColWidths(initial.listWidths || {});
      setActiveViewName(initial.name);
      await persistSetting(selectedModel, next);
    }
  }, [selectedModel, workbenchSetting, persistSetting]);

  const deleteView = useCallback(async (name: string) => {
    if (!selectedModel || layoutSaveRefused(selectedModel) || !confirm(`Delete layout "${name}"?`)) return;
    const cur = workbenchSetting ?? { list: [], detail: [] };
    const next: WorkbenchFieldsSetting = { ...cur, views: (cur.views || []).filter((v) => v.name !== name) };
    setWorkbenchSetting(next);
    if (activeViewName === name) setActiveViewName(null);
    await persistSetting(selectedModel, next);
  }, [selectedModel, workbenchSetting, activeViewName, persistSetting, layoutSaveRefused]);

  // Row selection
  const toggleRow = useCallback((id: number) => setSelectedRowIds((p) => { const n = new Set(p); if (n.has(id)) { n.delete(id); } else { n.add(id); } return n; }), []);
  const selectAllRows = useCallback(() => setSelectedRowIds(new Set(records.map((r) => numId(r.id)).filter((n): n is number => n !== null))), [records]);

  // CSV export
  const exportCSV = useCallback(() => {
    const fields = visibleListFields;
    const lines = [fields.join(','), ...displayRecords.map((r) =>
      fields.map((f) => { const s = typeof r[f] === 'object' && r[f] !== null ? JSON.stringify(r[f]) : String(r[f] ?? ''); return s.includes(',') || s.includes('"') || s.includes('\n') ? `"${s.replace(/"/g, '""')}"` : s; }).join(',')
    )];
    const blob = new Blob([lines.join('\n')], { type: 'text/csv;charset=utf-8;' });
    const a = document.createElement('a'); a.href = URL.createObjectURL(blob);
    a.download = `${selectedModel || 'export'}_${new Date().toISOString().slice(0, 10)}.csv`;
    a.click(); URL.revokeObjectURL(a.href);
  }, [displayRecords, visibleListFields, selectedModel]);

  // Validation errors — field-keyed dict, empty = valid
  const [validationErrors, setValidationErrors] = useState<Record<string, string>>({});

  // Save record — validate first, accumulate all errors
  /** The field grid's Save; true when the server took it. */
  const handleSaveRecord = useCallback(async (): Promise<boolean> => {
    if (!selectedModel || !selectedRecord) return false;
    // Client-side validation (accumulates all errors, does not stop at first)
    const { validateRecord, hasErrors } = await import('@/utils/validateRecord');
    const errors = validateRecord(selectedRecord, fieldBehaviors, visibleDetailFields);
    setValidationErrors(errors);
    if (hasErrors(errors)) return false;
    try {
      await saveRecord(selectedModel, changedFields(loadedRecordRef.current, selectedRecord));
      setIsDirty(false); setValidationErrors({}); fetchRecords();
      // Re-fetch detail to get updated version (prevents 412 on next save)
      if (selectedId != null) {
        const d = await getRecord(selectedModel, selectedId) as { record?: unknown };
        loadedRecordRef.current = toRec(d?.record);
        setSelectedRecord(loadedRecordRef.current);
      }
      return true;
    } catch (e) {
      // The server's own sentence, as the form's save shows a refusal. The edit stays on screen, unsaved.
      const msg = refusalMessage(e);
      dbLog.error('handleSaveRecord:failed', { model: selectedModel, error: msg });
      dispatch(showToast({ message: `Save failed: ${msg}`, type: 'error' }));
      return false;
    }
  }, [selectedModel, selectedRecord, fieldBehaviors, visibleDetailFields, fetchRecords, dispatch]);

  // Delete record — doSafeSelect: auto-select adjacent record after delete
  const handleDeleteRecord = useCallback(async () => {
    if (!selectedModel || !selectedId) return;
    // Two confirmations, as every record delete has (and Delete Selected already had).
    const named = `${modelLabel} ${records.find((r) => numId(r.id) === selectedId)?.ida || `#${selectedId}`}`;
    if (!confirm(`Delete ${named}?`)) return;
    if (!confirm(`CONFIRM: Permanently delete ${named}. This cannot be undone.`)) return;
    try {
      await deleteRecord(selectedModel, selectedId);
    } catch (e) {
      // The server's own sentence, as the form's save shows a refusal: a journalized document says how it is reversed.
      dispatch(showToast({ message: `Not deleted: ${refusalMessage(e)}`, type: 'error' }));
      return;
    }
    const idx = records.findIndex((r) => numId(r.id) === selectedId);
    const filtered = records.filter((r) => numId(r.id) !== selectedId);
    setRecords(filtered);
    const nextIdx = Math.min(idx, filtered.length - 1);
    if (nextIdx >= 0) {
      const next = filtered[nextIdx];
      setSelectedId(numId(next.id));
      loadedRecordRef.current = next;
      setSelectedRecord(next);
    } else {
      setSelectedRecord(null);
      setSelectedId(null);
    }
  }, [selectedModel, selectedId, modelLabel, records, dispatch]);

  // Protected layouts — never overwrite these
  const PROTECTED_VIEWS = ['alice_guess', 'alphabetical', 'alpha', 'best_guess', 'flat'];

  // Update list fields — persists to data.list (survives reload) but does NOT touch named views.
  // User must explicitly Save/Save As to commit to a named view.
  const updateListLayout = useCallback(async (fields: (string | FieldSpec)[], dialogWidths?: Record<string, number>) => {
    if (!selectedModel) return;
    const effectiveWidths = { ...colWidths, ...(dialogWidths || {}) };
    const cur = workbenchSetting ?? { list: [], detail: [] };
    const specs = toFieldSpecs(fields, schemaFormats).map(s => ({
      ...s, width: s.width || effectiveWidths[s.field] || undefined,
    }));
    const next: WorkbenchFieldsSetting = { ...cur, list: specs };
    setWorkbenchSetting(next);
    await persistSetting(selectedModel, next);
  }, [selectedModel, workbenchSetting, colWidths, persistSetting, schemaFormats]);

  // Update detail fields — persists to data.detail but does NOT touch named views.
  const updateDetailLayout = useCallback(async (fields: (string | FieldSpec)[], sizes: Record<string, number>) => {
    if (!selectedModel) return;
    const cur = workbenchSetting ?? { list: [], detail: [] };
    const specs = toFieldSpecs(fields, schemaFormats);
    const next: WorkbenchFieldsSetting = { ...cur, detail: specs };
    setWorkbenchSetting(next);
    setDetailRowSizes(sizes);
    await persistSetting(selectedModel, next);
  }, [selectedModel, workbenchSetting, colWidths, persistSetting, schemaFormats]);

  const filterColumns = useCallback((filters: Record<string, string>) => {
    setPage(0);
    setColumnFilters({ model: selectedModel, params: columnFilterParams(filters, listBehaviors) });
  }, [selectedModel, listBehaviors]);

  const columnsFiltered = columnFilters?.model === selectedModel;

  return {
    modelFormatting,
    periodField,
    // Model
    modelNames, loadingModels, modelsError, selectedModel, modelLabel, modelParam,
    handleSelectModel,
    // Records
    records, setRecords, recordsLoading, recordsError, totalRecords, setTotalRecords, page, setPage, totalPages,
    displayRecords, listQuery: listQueryRef, fetchRecords, filterColumns, columnsFiltered,
    // Search
    searchTerm, setSearchTerm,
    // Sort
    sort, handleSort, canSort, canFilter, canSave,
    // Selection
    selectedId, setSelectedId, selectedRecord, setSelectedRecord, isDirty, setIsDirty,
    selectedRowIds, setSelectedRowIds, subsetMode, setSubsetMode,
    toggleRow, selectAllRows,
    // Fields
    allFields, visibleListFields, visibleDetailFields,
    listFieldSpecs, detailFieldSpecs, specWidths,
    workbenchSetting, toggleField, bulkSetFields,
    // Layouts
    savedViews, activeViewName, saveView, loadView, deleteView, resetLayout,
    workbenchSettingId,
    // Related panels
    relatedModels: workbenchSetting?.related || [],
    setRelatedModels: async (models: string[]) => {
      if (!selectedModel) return;
      const cur = workbenchSetting ?? { list: [], detail: [] };
      const next = { ...cur, related: models };
      setWorkbenchSetting(next);
      await persistSetting(selectedModel, next);
    },
    // Columns
    colWidths, setColWidths, handleColumnDrop, handleResizeStart, handleWidthClick,
    // Field behaviors
    fieldBehaviors: listBehaviors, calculatedFields, detailRowSizes, setDetailRowSizes, leafDeclarations,
    // Field groups
    fieldGroups, currentCollapsed, toggleFieldGroup,
    // CRUD
    updateField, discardRecordEdits, handleSaveRecord, handleDeleteRecord, validationErrors,
    updateListLayout,
    updateDetailLayout,
    // Export
    exportCSV,
  };
}
