/* LastChecked: 2026-11-05 | WhereUsed: DbForm, PanelSectionRenderer | WhoCreated: Bill+Claude */
/**
 * panelRegistry — Maps tab content names to panel components.
 *
 * Each entry receives a standard PanelContext and returns a ReactElement.
 * Models declare their tabs in layout JSON; the registry resolves the component.
 * Add new panels here — no switch statements in detail pages.
 */
import { ChecklistPanel } from '@/apps/common/components/panels/ChecklistPanel';
import type { ReactElement } from 'react';
import type { ChannelDef } from '@/apps/common/components/panels/CommentsPanel';

// ── Standard context passed to every panel ──
export interface PanelContext {
  modelName: string;
  recordId: number;
  data: any;
  isEditing: boolean;
  /** The form holds edits that are not saved yet. Not the same as isEditing: with detail.auto_edit, the default,
   *  a form is in edit from the moment it opens and again after every save. */
  hasChanges?: boolean;
  onFieldChange: (field: string, value: unknown) => void;
  onRefresh: () => void;
  ensureWindow: (path: string, title: string) => void;
  /** Section config from the layout Setting JSON */
  sectionConfig?: { channels?: ChannelDef[]; [key: string]: unknown };
  /** The form adds a tab for a model just linked ("+ link"). */
  addTab?: (model: string) => void;
  /** The tabs and panels the form shows now, which "+ link" does not offer again. */
  tabs?: string[];
  /** The server's may_checklist for this record: whether this person asks and signs off a checklist on it. */
  mayChecklist?: boolean;
}

type PanelRenderer = (ctx: PanelContext) => ReactElement;

// ── Lazy imports — panels load on first tab click ──
import { lazy, Suspense, createElement, useEffect, useState } from 'react';
import type React from 'react';
import { getInventoryLayers } from '@/api/workorderApi';
import { formatCurrency } from '@/utils/stringUtils';
import { formatDt } from '@/utils/fieldFormatters';
import { madeInWaits } from '@/services/madeIn';

const CommPanel = lazy(() => import('@/apps/communications/components/CommPanel'));
const LinkedRecordsPanel = lazy(() => import('@/apps/common/components/panels/LinkedRecordsPanel').then(m => ({ default: m.LinkedRecordsPanel })));
const CommentsPanel = lazy(() => import('@/apps/common/components/panels/CommentsPanel'));
const FinancialsPanel = lazy(() => import('@/apps/common/components/panels/FinancialsPanel'));
const OrgFinancialsPanel = lazy(() => import('@/apps/orgs/components/OrgFinancialsPanel'));
const TransactionsPanel = lazy(() => import('@/apps/common/components/panels/TransactionsPanel'));
const ProjectKanbanPanel = lazy(() => import('@/apps/common/components/panels/ProjectKanbanPanel'));
const ProjectGanttPanel = lazy(() => import('@/apps/common/components/panels/ProjectGanttPanel'));
const ProjectActionGantt = lazy(() => import('@/apps/common/components/panels/ProjectActionGantt'));
const BomPanel = lazy(() => import('@/apps/products/components/BomPanel'));
const CatalogLinesPanel = lazy(() => import('@/apps/products/components/CatalogLinesPanel'));
const CycleCountPanel = lazy(() => import('@/apps/products/components/CycleCountPanel'));
const DataGrid = lazy(() => import('@/components/common/DataGrid'));
const DbColumns = lazy(() => import('@/apps/common/components/panels/DbColumns').then(m => ({ default: m.DbColumns })));
const LazyActionTime = lazy(() => import('@/components/clock/ActionTime'));
const LazyBillableWidget = lazy(() => import('@/components/widgets/BillableWidget').then(m => ({ default: m.BillableWidget })));
const LazyFileUploadPanel = lazy(() => import('@/components/common/FileUploadPanel'));
const AdjustmentPanel = lazy(() => import('@/apps/transactions/components/AdjustmentPanel'));
const InsurancePanel = lazy(() => import('@/apps/transactions/packing/InsurancePanel'));
const SharePanel = lazy(() => import('@/components/common/SharePanel'));

const fallback = createElement('div', { className: 'p-4 text-xs text-slate-400' }, 'Loading...');
const wrap = (el: ReactElement) => createElement(Suspense, { fallback }, el);
const waits = (why: string) => createElement('div', { className: 'p-4 text-xs text-slate-400', 'data-wc': 'panel-waits' }, why);
const placeholder = (label: string) => createElement('div', { className: 'p-4 text-xs text-slate-400' }, `${label} — coming soon`);

// ── Registry ──

const registry: Record<string, PanelRenderer> = {
  // === Common panels (all models) ===
  // A record's actions are those it lists in refs.links.action; each lists the record back
  // (two-sided links, Bill 2026-10-31). One panel code for every list.
  actions: (ctx) => wrap(createElement(LinkedRecordsPanel, {
    linkedModel: 'action', parentModel: ctx.modelName, parentId: ctx.data?.id, parentRecord: ctx.data, defaultCollapsed: false,
  })),

  // A record's documents are those it lists in refs.links.document, each listing it back; the
  // upload under the rows makes the document and adds it there.
  documents: (ctx) => wrap(createElement(LinkedRecordsPanel, {
    linkedModel: 'document', parentModel: ctx.modelName, parentId: ctx.data?.id, parentRecord: ctx.data, defaultCollapsed: false,
  }, createElement(LazyFileUploadPanel, { modelName: ctx.modelName, recordId: ctx.recordId, recordIda: ctx.data?.ida, className: 'px-3 py-1' }))),

  notes: (ctx) => wrap(createElement(CommentsPanel, {
    entityType: ctx.modelName,
    entityId: ctx.data.id,
    comments: ctx.data.comments,
    isEditing: ctx.isEditing,
    channels: ctx.sectionConfig?.channels,
    onChange: (comments: any) => ctx.onFieldChange('comments', comments),
  })),

  comments: (ctx) => wrap(createElement(CommentsPanel, {
    entityType: ctx.modelName,
    entityId: ctx.data.id,
    comments: ctx.data.comments,
    isEditing: ctx.isEditing,
    channels: ctx.sectionConfig?.channels,
    onChange: (comments: any) => ctx.onFieldChange('comments', comments),
  })),

  // === Contact panels ===
  communications: (ctx) => {
    const contactId = ctx.modelName === 'contact' ? ctx.data.id : ctx.data.contact_id;
    const source = ctx.modelName === 'contact' ? ctx.data : (ctx.data._contact || ctx.data);
    if (!contactId) return placeholder('No contact linked');
    return wrap(createElement(CommPanel, {
      contactId,
      emails: source.refs?.links?.email || [],
      phones: source.refs?.links?.phone || [],
      addresses: source.refs?.links?.address || [],
      domains: source.refs?.links?.domain || [],
      onRefresh: ctx.onRefresh,
    }));
  },

  kanban: (ctx) => {
    const contactId = ctx.modelName === 'contact' ? ctx.data.id : ctx.data.contact_id;
    if (!contactId) return placeholder('No contact linked');
    return wrap(createElement(ProjectKanbanPanel, { contactId }));
  },

  gantt: (ctx) => {
    // For projects: show action-level Gantt with dependencies + critical path
    if (ctx.modelName === 'project' || ctx.modelName === 'tx_projects') {
      return wrap(createElement(ProjectActionGantt, { projectId: ctx.data.id }));
    }
    // For contacts: show project-level timeline
    const contactId = ctx.modelName === 'contact' ? ctx.data.id : ctx.data.contact_id;
    if (!contactId) return placeholder('No contact linked');
    return wrap(createElement(ProjectGanttPanel, { contactId }));
  },

  // === Linked record panels — all use LinkedRecordsPanel for consistent db.panel behavior ===
  contacts: (ctx) => wrap(createElement(LinkedRecordsPanel, {
    linkedModel: 'contact', parentModel: ctx.modelName, parentId: ctx.data?.id, parentRecord: ctx.data, defaultCollapsed: false,
  })),

  // An org's documents by their own customer / vendor / rep field — never a copy on the org.
  transactions: (ctx) => wrap(createElement(TransactionsPanel, {
    orgId: ctx.data?.id, orgType: ctx.data?.org_type || ctx.modelName,
  })),

  purchases: (ctx) => wrap(createElement(LinkedRecordsPanel, {
    linkedModel: 'purchase', parentModel: ctx.modelName, parentId: ctx.data?.id, parentRecord: ctx.data, defaultCollapsed: false,
  })),

  organizations: (ctx) => {
    const orgData = [
      ...(ctx.data.refs?.links?.customer ? [{ type: 'Customer', ...ctx.data.refs.links.customer }] : []),
      ...(ctx.data.refs?.links?.vendor ? [{ type: 'Vendor', ...ctx.data.refs.links.vendor }] : []),
    ];
    return wrap(createElement(DbColumns, {
      storageKey: `panel:${ctx.modelName}:organizations`,
      columns: [
        { key: 'type', label: 'type', width: '80px', className: 'font-semibold text-slate-600 dark:text-slate-300', render: (r: any) => String(r.type ?? '—') },
        { key: 'company', label: 'company', className: 'text-slate-800 dark:text-slate-200', render: (r: any) => String(r.company ?? r.name ?? '—') },
        { key: 'ida', label: 'ida', width: '70px', className: 'font-mono text-slate-500 dark:text-slate-400', render: (r: any) => String(r.ida ?? '—') },
      ],
      data: orgData,
      rowKey: (r: any) => `${r.type}-${r.id ?? r.ida}`,
      compact: true,
    }));
  },

  // === Item panels ===
  bom: (ctx) => wrap(createElement(BomPanel, {
    itemId: ctx.data.id,
    itemCode: ctx.data.ida || ctx.data.item_code || `#${ctx.data.id}`,
  })),

  catalog_lines: (ctx) => wrap(createElement(CatalogLinesPanel, { catalogId: ctx.data.id })),

  // An item's serials, cross references and specifications: the records whose item_id is the
  // item — the shared list, columns from each model's layout.panel.
  serials: (ctx) => wrap(createElement(LinkedRecordsPanel, {
    linkedModel: 'serial', parentModel: ctx.modelName, parentId: ctx.data?.id, parentRecord: ctx.data, byField: 'item_id',
    chipField: 'status', title: 'Serials', defaultCollapsed: false,
  })),

  // What is in a package, and where its carrier has said it is: the record's own rows.
  contents: (ctx) => wrap(createElement(DbColumns, {
    storageKey: `panel:${ctx.modelName}:contents`,
    columns: ['ida', 'description', 'quantity', 'weight', 'lot', 'serials'].map((key) => (
      { key, label: key, render: (r: any) => String(r[key] ?? '') })),
    data: ctx.data?.contents?.items || [],
    rowKey: (r: any) => String(r.line_id),
    compact: true,
  })),
  events: (ctx) => wrap(createElement(DbColumns, {
    storageKey: `panel:${ctx.modelName}:events`,
    columns: [
      { key: 'dt', label: 'dt', render: (r: any) => formatDt(r.dt, 'datetime') },
      ...['status', 'location', 'message'].map((key) => ({ key, label: key, render: (r: any) => String(r[key] ?? '') })),
    ],
    data: ctx.data?.events || [],
    rowKey: (r: any) => `${r.dt}-${r.status}`,
    compact: true,
  })),

  // A package's insurance, premium and claim, entered on its own page (package~insure).
  insurance: (ctx) => wrap(createElement(InsurancePanel, {
    key: `${ctx.recordId}-${ctx.data?.version}`, record: ctx.data, onSaved: ctx.onRefresh })),

  // The packages of an order, an invoice or a customer: the records whose own field names it. They are
  // made and changed on the packing screen (order~pack), never here.
  packages: (ctx) => wrap(createElement(LinkedRecordsPanel, {
    linkedModel: 'package', parentModel: ctx.modelName, parentId: ctx.data?.id, parentRecord: ctx.data, byField: `${ctx.modelName}_id`,
    chipField: 'status', editable: false, title: 'Packages', defaultCollapsed: false,
  })),

  xref: (ctx) => wrap(createElement(LinkedRecordsPanel, {
    linkedModel: 'item_xref', parentModel: ctx.modelName, parentId: ctx.data?.id, parentRecord: ctx.data, byField: 'item_id',
    title: 'Cross references', defaultCollapsed: false,
  })),

  specs: (ctx) => wrap(createElement(LinkedRecordsPanel, {
    linkedModel: 'specification', parentModel: ctx.modelName, parentId: ctx.data?.id, parentRecord: ctx.data, byField: 'item_id',
    title: 'Specifications', defaultCollapsed: false,
  })),

  // An item's cost layers from the inventory service view (it computes what remains), by warehouse.
  layers: (ctx) => wrap(createElement(LinkedRecordsPanel, {
    linkedModel: 'inventory_layer', parentModel: ctx.modelName, parentId: ctx.data?.id, parentRecord: ctx.data, byField: 'item_id',
    read: getInventoryLayers, editable: false, title: 'Inventory layers', defaultCollapsed: false,
    groupBy: (l: any) => l.warehouse_name || l.warehouse_code || 'Default',
    // Sums of the server's per-layer values; the view has no per-warehouse total.
    groupSummary: (rows: any[]) => `${rows.reduce((s, l) => s + Number(l.remaining || 0), 0)} units | ${
      formatCurrency(rows.reduce((s, l) => s + Number(l.remaining || 0) * Number(l.landed || 0), 0))} value`,
  })),

  counts: (ctx) => wrap(createElement(CycleCountPanel, { itemId: ctx.data.id })),

  // === Action panels ===
  touches: (ctx) => wrap(createElement(LinkedRecordsPanel, {
    linkedModel: 'touch', parentModel: ctx.modelName, parentId: ctx.data?.id, parentRecord: ctx.data, defaultCollapsed: false,
  })),

  linked_action: (ctx) => {
    // Touch's parent action
    const actionId = ctx.data.action_id || ctx.data.refs?.parents?.action;
    if (!actionId) return placeholder('No action linked');
    return wrap(createElement(DataGrid, {
      records: [{ id: actionId, action: ctx.data._action_title || `Action #${actionId}` }],
      columns: ['id', 'action'],
      sort: null,
      onSort: () => {},
      onSelectRecord: (id: any) => ctx.ensureWindow(`/action/${id}`, `Action #${id}`),
      fontSize: 11,
    }));
  },

  linked_contact: (ctx) => {
    const contactId = ctx.data.contact_id;
    if (!contactId) return placeholder('No contact linked');
    return wrap(createElement(DataGrid, {
      records: [{ id: contactId, name: ctx.data._contact_name || `Contact #${contactId}` }],
      columns: ['id', 'name'],
      sort: null,
      onSort: () => {},
      onSelectRecord: (id: any) => ctx.ensureWindow(`/contact/${id}`, `Contact #${id}`),
      fontSize: 11,
    }));
  },

  // === Placeholders ===
  // === Communication panels (contact model) ===
  phone: (ctx) => wrap(createElement(LinkedRecordsPanel, {
    linkedModel: 'phone', parentModel: ctx.modelName, parentId: ctx.data?.id, parentRecord: ctx.data, defaultCollapsed: false,
  })),
  email: (ctx) => wrap(createElement(LinkedRecordsPanel, {
    linkedModel: 'email', parentModel: ctx.modelName, parentId: ctx.data?.id, parentRecord: ctx.data, defaultCollapsed: false,
  })),
  domain: (ctx) => wrap(createElement(LinkedRecordsPanel, {
    linkedModel: 'domain', parentModel: ctx.modelName, parentId: ctx.data?.id, parentRecord: ctx.data, defaultCollapsed: false,
  })),
  address: (ctx) => wrap(createElement(LinkedRecordsPanel, {
    linkedModel: 'address', parentModel: ctx.modelName, parentId: ctx.data?.id, parentRecord: ctx.data, defaultCollapsed: false,
  })),

  // === Combined billing panel (the clock's time entries + billable fields) ===
  billing: (ctx) => {
    const timesEl = createElement(LazyActionTime, { actionId: Number(ctx.data?.id), billable: ctx.data?.config?.billable });
    const billableEl = createElement(LazyBillableWidget, {
      name: 'config.billable',
      value: ctx.data?.config?.billable ?? { is_billable: true, rate_unit: 'hour', currency: 'USD' },
      onChange: (v: any) => ctx.onFieldChange('config.billable', v),
      disabled: false,
      record: ctx.data,
    });
    return wrap(createElement('div', { className: 'space-y-2' }, timesEl, billableEl));
  },

  // Legacy aliases — point to combined billing panel
  times: (ctx) => registry.billing(ctx),
  billable: (ctx) => registry.billing(ctx),

  files: (ctx) => madeInWaits(ctx.modelName, ctx.data) ? waits(madeInWaits(ctx.modelName, ctx.data)!) : wrap(createElement(LazyFileUploadPanel, {
    modelName: ctx.modelName,
    recordId: ctx.recordId,
    recordIda: ctx.data?.ida,
  })),

  // A document's private links, for people without a login (document~share).
  share: (ctx) => (ctx.data?.id ? wrap(createElement(SharePanel, { documentId: ctx.data.id })) : waits('Save the document first.')),

  financials: (ctx) => {
    // Org models have ctx.data.financial; transaction models have ctx.data.totals
    if (ctx.data.financial) {
      return wrap(createElement(OrgFinancialsPanel, {
        financial: ctx.data.financial,
        orgType: ctx.data.org_type,
        orgTypes: ctx.data.org_types,
        currency: ctx.data.currency,
      }));
    }
    return wrap(createElement(FinancialsPanel, {
      modelName: ctx.modelName,
      totals: ctx.data.totals,
      currency: ctx.data.currency,
      // The parent's value and what is left on it, labelled as the parent's (Bill, 2026-11-08).
      parent: ctx.data.parent_summary ?? null,
      posted: ctx.data.posted_cost ?? null,
    }));
  },

  org_financials: (ctx) => wrap(createElement(OrgFinancialsPanel, {
    financial: ctx.data.financial,
    orgType: ctx.data.org_type,
    orgTypes: ctx.data.org_types,
    currency: ctx.data.currency,
  })),

  // An inventory adjustment's lines, its preview and Complete (workorder layout.form.adjustment)
  adjustment: (ctx) => wrap(createElement(AdjustmentPanel, { ctx })),

  // The record's questions and answers (docs.question_answer; the layouts' tab is named qa — Bill, 2026-11-05).
  qa: (ctx) => wrap(createElement(ChecklistPanel, {
    parentModel: ctx.modelName, parentId: ctx.data?.id, parentRecord: ctx.data, mayChecklist: ctx.mayChecklist === true,
  })),

  // "+ link": every model as a button; one click lists it in refs.links and opens its tab.
  link: (ctx) => madeInWaits(ctx.modelName, ctx.data) ? waits(madeInWaits(ctx.modelName, ctx.data)!) : createElement(LinkPicker, { data: ctx.data, modelName: ctx.modelName,
    tabs: ctx.tabs ?? [], onLinked: ctx.addTab ?? (() => ctx.onRefresh()) }),
};

// ── The kinds of record a record links ──

/** The kind of record a layout's tab or panel lists, where its name is not the kind's own. */
const KIND_OF_TAB: Record<string, string> = {
  actions: 'action', documents: 'document', contacts: 'contact', touches: 'touch', purchases: 'purchase', packages: 'package',
  serials: 'serial', xref: 'item_xref', specs: 'specification', layers: 'inventory_layer', bom: 'bill_of_material',
  catalog_lines: 'catalog_line', qa: 'question_answer',
};
export const kindOfTab = (content: string): string => KIND_OF_TAB[content] ?? content;

/** The record names it in a field of its own: an order's customer, a contact's rep. */
const ownFieldOf = (data: any, kind: string): unknown => data?.[`${kind}_id`] ?? data?.[kind]?.id ?? data?.[kind];
const hasOwnField = (data: any, kind: string): boolean => !!data && (`${kind}_id` in data || kind in data);

/** The kinds refs.links holds records of that no tab or panel of the layout lists: each is a tab. A kind was a tab only while
 *  the page that linked it stayed open; reopened, its records showed nowhere (live walk 2027-01-01). Left out: a kind whose only
 *  record is the one a field of this record already shows, and a document's lines, which the form lists. */
export function linkedKinds(data: any, layoutPanels: string[]): string[] {
  const shown = new Set(layoutPanels.map(kindOfTab));
  return Object.entries(data?.refs?.links ?? {}).filter(([kind, rows]) => Array.isArray(rows) && rows.length > 0
    && !shown.has(kind) && !kind.endsWith('_line')
    && !rows.every((row) => String(row?.id ?? row) === String(ownFieldOf(data, kind)))).map(([kind]) => kind);
}

/** + link — shows all available models as clickable buttons (was TabsRenderer's). */
const LinkPicker: React.FC<{ data: any; modelName: string; tabs: string[]; onLinked: (model: string) => void }> = ({ data, modelName, tabs, onLinked }) => {
  const [models, setModels] = useState<string[]>([]);
  useEffect(() => {
    import('@/api/wcapi').then(({ getModelNames }) => getModelNames()).then((res: any) => {
      setModels(Array.isArray(res?.model_names) ? res.model_names.sort() : []);
    }).catch(() => {});
  }, []);
  // Offered: a kind with no tab, which the record does not link yet, or whose list is empty (linked once, never filled).
  // One with records is never offered, since choosing it writes an empty list; nor one a field of the record names.
  const links = data?.refs?.links || {};
  const shown = new Set(tabs.map(kindOfTab));
  const isEmpty = (m: string) => Array.isArray(links[m]) && links[m].length === 0;
  const offered = (m: string) => m !== modelName && !shown.has(m) && (!(m in links) || (isEmpty(m) && !hasOwnField(data, m)));
  return createElement('div', { style: { display: 'flex', flexWrap: 'wrap', gap: 4 } },
    models.filter(offered).map((m) => createElement('button', {
      key: m,
      className: 'px-2 py-0.5 rounded db-font-xs transition-colors',
      style: { border: '1px solid var(--db-border)', color: 'var(--db-text-dim)', background: 'var(--db-surface-alt)' },
      onClick: () => {
        if (isEmpty(m)) { onLinked(m); return; }
        import('@/api/wcapi').then(({ saveRecord }) => saveRecord(modelName, { id: data.id, [`refs.links.${m}`]: [] }))
          .then(() => onLinked(m)).catch(() => {});
      },
    }, m)));
};

// ── Public API ──

export function renderPanel(content: string, ctx: PanelContext): ReactElement {
  const renderer = registry[content];
  if (renderer) return renderer(ctx);
  // A tab named for a model the record links (one "+ link" added) lists those records.
  if (ctx.data?.id) {
    return wrap(createElement(LinkedRecordsPanel, {
      linkedModel: content, parentModel: ctx.modelName, parentId: ctx.data.id, parentRecord: ctx.data, defaultCollapsed: false,
    }));
  }
  return placeholder(`Unknown panel: ${content}`);
}

/** Register a custom panel at runtime (e.g., from a plugin) */
export function registerPanel(content: string, renderer: PanelRenderer): void {
  registry[content] = renderer;
}

// Tab declarations live in wc:model Settings (config.layout.form.default → tabs section).
// seed_layouts writes them (apps/core/layouts). No hardcoded tab config here.
