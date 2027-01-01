/* LastChecked: 2026-08-14 | WhereUsed: DataBrowser route | WhoCreated: Bill+Claude */
import ValueLabel from '@/components/common/ValueLabel';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { labelOfValue, selectOptionsOf } from '@/utils/fieldBehaviorsOf';
import { getUI, setUI } from '@/utils/contactUI';
import { useAppSelector } from '../../store/hooks';
import { usePermissions } from '../../context/PermissionsContext';
import type { DraftGetter } from '../../hooks/useFormDraft';
import { useDispatch } from 'react-redux';
import { showToast } from '../../store/slices/toastSlice';
import { ADJUSTMENT_LIST } from './adjustmentList';
import { askTwice } from '@/utils/askTwice';
import { deleteFromPage } from '@/components/common/deleteFromPage';
import { EMAIL_DOCUMENTS, actsOnSelection, runOnSelection } from './reportOnSelection';
import { labelsOf, onSelection } from './onSelection';
import { pickedOne, readPrintedList } from './printedList';
import { useWindowInFront } from '@/context/WindowInFrontContext';
import { useWindowPath } from '@/context/WindowPathContext';
import { useWindowManagerSafe } from '@/context/WindowManagerContext';
import { reopenWithEdits } from '@/hooks/closedDrafts';
import { registerToastAction } from '@/utils/toastActions';
import { useDataBrowser, numId, toFieldNames, type FieldSpec } from '../../hooks/useDataBrowser';
import { getDetailViewPref, isStaffUser, type DetailViewPref } from '../../layout/MacTopBar';
import JsonEnvelopePanel from '../../components/common/JsonEnvelopePanel';
import FieldOrderDialog from '../../components/common/FieldOrderDialog';
import RelatedDialog from '../../components/common/RelatedDialog';
import ReportsDialog, { type ReportRecord } from '../../components/common/ReportsDialog';
import { selectCompanyInfo } from '../../store/slices/companySlice';
import MarkdownEditor, { type FieldPath } from '../../components/common/MarkdownEditor';
import DataGrid from '../../components/common/DataGrid';
import { getRecord, getRecords } from '../../api/wcapi';
import ToolbarIcon from '../../components/common/ToolbarIcon';
import { WorkflowSelect, callCommand, isPublisherLogin } from '../../components/common/WorkflowSelect';
import { madeDocument, type MadeDocument } from '../../apps/transactions/utils/madeDocument';
import { TB } from '../../components/common/toolbarActions';
import DedupPanel from '../../components/common/DedupPanel';
import { useReportShortcuts } from '../../hooks/useReportShortcuts';
import { openUniversalPrint } from '../../components/print/UniversalPrint';
import { fetchPrintLayout } from '../../hooks/usePrintLayout';
import QueryBuilderPanel from '../../components/common/QueryBuilderPanel';
import { useItemImagePopup } from '@/components/common/ItemImagePopup';
import { TouchBar, TOUCH_MODELS } from './TouchBar';
import ReportUses from './ReportUses';
import { MatchCandidatesPanel } from './MatchCandidatesPanel';
import { GroupedDetailFields } from './GroupedDetailFields';
import { JsonSchemaTree } from '../../components/widgets/JsonSchemaTree';
import { themes, type ThemeKey } from './dbThemes';
import { APP_DETAIL_ROUTES, APP_DETAIL_COMPONENTS, FORM_FOR_ANY_MODEL } from './dbRoutes';
import './DataBrowser.css';
import ItemImage from '@/components/common/ItemImage';

// ---------------------------------------------------------------------------
// Extracted components — each in its own file in this directory:
// RelatedPanel, SpawnLinks, TouchBar,
// MatchCandidatesPanel, GroupedDetailFields, dbThemes
// ---------------------------------------------------------------------------

// Names copied from a contact: chosen by linking the contact, never typed in a list (Bill, 2026-10-31).
const COPIED_NAMES = new Set(['attention', 'attention_rep']);

// Btn helper — uses CSS classes from DataBrowser.css
const Btn: React.FC<{
  variant?: 'default' | 'primary' | 'save' | 'danger' | 'ghost';
  small?: boolean; disabled?: boolean; title?: string;
  onClick?: (e: React.MouseEvent) => void; children: React.ReactNode;
  t?: any;
}> = ({ variant = 'default', small, disabled, title, onClick, children }) => (
  <button
    className={`db-btn ${small ? 'db-btn--small' : ''} ${variant !== 'default' ? `db-btn--${variant}` : ''}`}
    disabled={disabled} title={title} onClick={onClick}>{children}</button>
);


// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const DataBrowser: React.FC<{ defaultModel?: string }> = ({ defaultModel }) => {
  const { isAuthenticated, user } = useAppSelector((s) => s.auth);

  // ── Image popup (cmd-click on ida fields) ─────────────────────────────────
  const [imagePopup, showImagePopup] = useItemImagePopup();
  const IDA_FIELDS = useMemo(() => new Set(['ida', 'ida_item', 'sku', 'item_num', 'item_code']), []);
  const handleCellClick = useCallback((e: React.MouseEvent, field: string, row: any) => {
    if (!IDA_FIELDS.has(field)) return;
    const ida = row[field];
    if (!ida || typeof ida !== 'string') return;
    showImagePopup(ida, (e.target as HTMLElement).getBoundingClientRect());
  }, [IDA_FIELDS, showImagePopup]);

  // ── Date range + Who filter (header bar) ──────────────────────────────────
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [staffFilter, setStaffFilter] = useState<number | ''>('');
  const [staffList, setStaffList] = useState<{ id: number; name: string }[]>([]);

  // Load staff list once
  useEffect(() => {
    (async () => {
      try {
        const res = await getRecords('contact', { is_staff: true, is_active: true, limit: 200 }) as any;
        const contacts = res?.results || res || [];
        setStaffList(
          contacts.map((c: any) => ({
            id: c.id,
            name: `${c.name_first || ''} ${c.name_last || ''}`.trim() || c.ida || `#${c.id}`,
          })).sort((a: any, b: any) => a.name.localeCompare(b.name))
        );
      } catch { /* staff list unavailable */ }
    })();
  }, []);

  // Query builder filters (from Filter panel)
  const [queryFilters, setQueryFilters] = useState<Record<string, unknown> | null>(null);

  // Build extra filters from date range + who + query builder
  const extraFilters = useMemo(() => {
    const f: Record<string, unknown> = {};
    // The period is a signal: the hook filters the model's declared period field with it
    // (its definition's config.period_field, from _model_detail; else dt_created). A GL row's
    // period is its document's date, dt_document (2026-11-27).
    if (dateFrom || dateTo) {
      f._period = {
        ...(dateFrom ? { gte: new Date(dateFrom + 'T00:00:00').getTime() } : {}),
        ...(dateTo ? { lte: new Date(dateTo + 'T23:59:59').getTime() } : {}),
      };
    }
    if (staffFilter) {
      f.contact_id = staffFilter;
    }
    // Merge query builder filters
    if (queryFilters) {
      Object.assign(f, queryFilters);
    }
    return Object.keys(f).length > 0 ? f : undefined;
  }, [dateFrom, dateTo, staffFilter, queryFilters]);

  const db = useDataBrowser(isAuthenticated, defaultModel, extraFilters);
  const { hasModelAccess } = usePermissions();
  // As the server's create right: a role that reads a model and makes none of it is not offered Add (Q822).
  const mayAdd = !!db.selectedModel && hasModelAccess(db.selectedModel, 'create');
  const mayChange = !!db.selectedModel && hasModelAccess(db.selectedModel, 'edit');
  // As the server's delete right: a role it refuses is not offered Delete or Del Sel (live test 2026-12-31).
  const mayDelete = (model: string) => !!model && hasModelAccess(model, 'delete');

  // Emit date range event for DDCardDashboard to re-tally cards
  useEffect(() => {
    window.dispatchEvent(new CustomEvent('wc3-date-range-changed', {
      detail: { dateFrom, dateTo, staffId: staffFilter || null },
    }));
  }, [dateFrom, dateTo, staffFilter]);

  // Date presets
  const setDatePreset = useCallback((preset: string) => {
    const today = new Date();
    const iso = (d: Date) => d.toISOString().slice(0, 10);
    const todayStr = iso(today);
    switch (preset) {
      case 'today':
        setDateFrom(todayStr); setDateTo(todayStr); break;
      case 'yesterday': {
        const d = new Date(today); d.setDate(d.getDate() - 1);
        const y = iso(d); setDateFrom(y); setDateTo(y); break;
      }
      case 'this_week': {
        const d = new Date(today); d.setDate(d.getDate() - d.getDay());
        setDateFrom(iso(d)); setDateTo(todayStr); break;
      }
      case 'this_month':
        setDateFrom(`${todayStr.slice(0, 7)}-01`); setDateTo(todayStr); break;
      case 'this_quarter': {
        const q = Math.floor(today.getMonth() / 3) * 3;
        setDateFrom(`${today.getFullYear()}-${String(q + 1).padStart(2, '0')}-01`);
        setDateTo(todayStr); break;
      }
      case 'ytd':
        setDateFrom(`${today.getFullYear()}-01-01`); setDateTo(todayStr); break;
      case 'tomorrow': {
        const d = new Date(today); d.setDate(d.getDate() + 1);
        const t = iso(d); setDateFrom(t); setDateTo(t); break;
      }
      case 'next_7': {
        const d = new Date(today); d.setDate(d.getDate() + 7);
        setDateFrom(todayStr); setDateTo(iso(d)); break;
      }
      case 'next_30': {
        const d = new Date(today); d.setDate(d.getDate() + 30);
        setDateFrom(todayStr); setDateTo(iso(d)); break;
      }
      case 'next_90': {
        const d = new Date(today); d.setDate(d.getDate() + 90);
        setDateFrom(todayStr); setDateTo(iso(d)); break;
      }
      case 'clear':
        setDateFrom(''); setDateTo(''); setStaffFilter(''); break;
    }
  }, []);

  const isStaff = isStaffUser(user);
  // ?view=form|detail shows this page one way without changing the saved choice (parade-form's
  // Form/Detail flip); staff only, like the selector.
  const [viewPref, setViewPref] = useState<DetailViewPref>(() => {
    const asked = new URLSearchParams(window.location.search).get('view');
    return isStaff && (asked === 'form' || asked === 'detail') ? asked : getDetailViewPref(isStaff);
  });

  // Listen for view pref changes from TopBar
  useEffect(() => {
    const handler = (e: Event) => {
      setViewPref(isStaff && (e as CustomEvent).detail.mode === 'detail' ? 'detail' : 'form');
    };
    window.addEventListener('wc3-view-pref-changed', handler);
    return () => window.removeEventListener('wc3-view-pref-changed', handler);
  }, [isStaff]);

  // What a workflow convert made, shown in the detail pane with its review lines until another
  // record is picked. The toolbar's Workflow only refreshed the list: To Purchase left an empty
  // purchase and To Receipt opened nothing (Bill, 2026-10-25/26).
  const [converted, setConverted] = useState<MadeDocument | null>(null);
  useEffect(() => { setConverted(null); }, [db.selectedModel, db.selectedId]);
  // Only staff see the grid (an always rule, Bill 2026-11-01): anyone else gets the model's form,
  // the layout form for a model with no form component of its own (until one form, plan 101).
  const formOf = (model: string) => (viewPref === 'form'
    ? (APP_DETAIL_COMPONENTS[model] ?? (isStaff ? null : FORM_FOR_ANY_MODEL)) : null);
  // The record in the detail pane, which every button of its toolbar acts on. The field grid shows the list's own
  // record. After To Order the toolbar still named the quote, and Delete asked to delete it (live test 2026-12-31).
  const made = converted && formOf(converted.model) ? converted : null;
  const shownModel = made?.model ?? db.selectedModel;
  const shownId = made?.id ?? db.selectedId;
  const readShown = async () => {
    if (!made) return db.selectedRecord;
    const answer = await getRecord(made.model, made.id) as { record?: Record<string, any> };
    return answer.record ?? null;
  };

  const companyInfo = useAppSelector(selectCompanyInfo);

  // --- Cmd+P print shortcut ---
  useReportShortcuts({
    model: db.selectedModel,
    enabled: !!db.selectedModel,
    onPrintPrimary: async () => {
      if (db.selectedId && db.selectedRecord) {
        try {
          const layout = await fetchPrintLayout(shownModel);
          await openUniversalPrint(await readShown(), companyInfo, layout);
        } catch (e) {
          console.error('[DataBrowser] Print failed:', e);
          setShowReportsDialog('detail');
        }
      } else {
        setShowReportsDialog(db.selectedId ? 'detail' : 'list');
      }
    },
    onOpenSelector: () => setShowReportsDialog(db.selectedId ? 'detail' : 'list'),
  });

  // --- Local UI state ---
  const [theme, setTheme] = useState<ThemeKey>(() => getUI<ThemeKey>('theme.active', 'dark'));
  // Theme is now unified via config.ui.theme.active
  const [listTheme, setListTheme] = useState<ThemeKey>(() => getUI<ThemeKey>('theme.active', 'dark'));
  const [detailTheme, setDetailTheme] = useState<ThemeKey>(() => getUI<ThemeKey>('theme.active', 'dark'));

  // Listen for theme changes from TopBar
  useEffect(() => {
    const handler = (e: Event) => {
      const { zone, mode } = (e as CustomEvent).detail;
      if (zone === 'all') setTheme(mode);
      if (zone === 'all' || zone === 'list') setListTheme(mode);
      if (zone === 'all' || zone === 'detail') setDetailTheme(mode);
    };
    window.addEventListener('wc3-zone-theme-changed', handler);
    return () => window.removeEventListener('wc3-zone-theme-changed', handler);
  }, []);

  // Sync zone themes when global theme changes
  useEffect(() => {
    setListTheme(theme);
    setDetailTheme(theme);
  }, [theme]);
  const [baseFontSizeNum, setBaseFontSizeNum] = useState<number>(() => {
    const active = getUI<string>('theme.active', 'dark');
    return getUI<number>(`theme.${active}.font.size`, 14);
  });
  const [showModelPicker, setShowModelPicker] = useState(false);
  const [modelFilterText, setModelFilterText] = useState('');
  const [showSaveDialog, setShowSaveDialog] = useState(false);
  const [saveLayoutName, setSaveLayoutName] = useState('');
  const [showLayoutDialog, setShowLayoutDialog] = useState<'list' | 'detail' | null>(null);
  const [pairedViewName, setPairedViewName] = useState<string | null>(null);
  const [showRelatedDialog, setShowRelatedDialog] = useState<'list' | 'detail' | null>(null);
  const [showReportsDialog, setShowReportsDialog] = useState<'list' | 'detail' | null>(null);
  const [showFilters, setShowFilters] = useState(false);
  const [showDedup, setShowDedup] = useState(false);
  const [showMarkdownTemplate, setShowMarkdownTemplate] = useState<'list' | 'detail' | null>(null);
  const [showSchemaTree, setShowSchemaTree] = useState(false);
  const [showReassignDialog, setShowReassignDialog] = useState(false);
  const [mdTemplateContent, setMdTemplateContent] = useState('');
  const [mdTemplateName, setMdTemplateName] = useState('');
  const [mdTemplateRows, setMdTemplateRows] = useState<any[]>([]);
  const [mdTemplateRecord, setMdTemplateRecord] = useState<Record<string, any> | null>(null);
  const modelInputRef = useRef<HTMLInputElement>(null);
  const modelSelectRef = useRef<HTMLSelectElement>(null);

  // ── Detail component state (reported via callbacks) ──
  const [detailIsEditing, setDetailIsEditing] = useState(true); // default true for app mode
  const [detailMayEdit, setDetailMayEdit] = useState<boolean | undefined>(undefined); // the form's may_edit, once read
  const [detailIda, setDetailIda] = useState<string | undefined>(undefined); // the number of the form's record, once read
  // Edit-in-list (Bill, 2026-10-31): offered only when the company turns it on
  // (company profile prefs.behavior.edit_in_list); off each time a model's list opens.
  const editInListOffered = useAppSelector((s) => s.company.behavior?.edit_in_list === true) && mayChange;
  const [editInList, setEditInList] = useState(false);
  useEffect(() => { setEditInList(false); }, [db.selectedModel]);
  const dispatch = useDispatch();
  // Apply to Selection: one value on one field of each selected row. A row the server refuses (a journalized
  // invoice set to void) is listed with its sentence; the others are changed.
  const applyToSelection = async (field: string, value: unknown, shown: string) => {
    const { saveRecord: sr } = await import('@/api/wcapi');
    await onSelection(Array.from(db.selectedRowIds), labelsOf(db.records), 'changed',
      (rid) => sr(db.selectedModel, { id: rid, [field]: value }), (toast) => dispatch(showToast(toast)), `${field} = ${shown}`);
    db.fetchRecords();
  };
  // Edits dropped when the open form moves to another row, kept for Undo (Bill, 2026-10-31):
  // no prompt in the way, nothing lost by accident.
  const detailDraftRef = useRef<DraftGetter | null>(null);
  const registerDraft = useCallback((get: DraftGetter) => { detailDraftRef.current = get; }, []);
  const [dropped, setDropped] = useState<{ id: number; draft: Record<string, any>; admin: boolean } | null>(null);
  const [restoring, setRestoring] = useState<{ id: number; draft: Record<string, any>; admin: boolean } | null>(null);
  const draftTaken = useCallback(() => setRestoring(null), []);          // handed to the form once, then forgotten
  useEffect(() => {
    if (!dropped) return;
    const t = setTimeout(() => setDropped(null), 12000);
    return () => clearTimeout(t);
  }, [dropped]);
  // The admin grid holds its edits in the list's record: put them back once that record loads.
  useEffect(() => {
    if (!restoring?.admin || numId(db.selectedRecord?.id) !== restoring.id) return;
    db.setSelectedRecord(restoring.draft as any); db.setIsDirty(true); setRestoring(null);
  }, [restoring, db.selectedRecord]);
  const detailSaveRef = useRef<(() => void) | null>(null);
  const detailCancelRef = useRef<(() => void) | null>(null);
  const detailSaveEditsRef = useRef<(() => Promise<boolean>) | null>(null);
  const detailRefreshRef = useRef<(() => void) | null>(null);
  const detailDeleteRef = useRef<(() => void) | null>(null);
  // What is typed in the pane is saved before a command or an email works from the stored record, as on the record's own
  // page; true when nothing is left unsaved. Workflow beside a list saved nothing first (live test 2027-01-01).
  const saveEdits = async () => (detailSaveEditsRef.current ? detailSaveEditsRef.current() : !db.isDirty || db.handleSaveRecord());
  // Discard, the button and Cmd+Z: the form drops its own edits; the field grid's are in the list's record. Selecting
  // the same record again, as both did, changed nothing (live test 2027-01-01).
  const inFront = useWindowInFront();
  const windowManager = useWindowManagerSafe();
  const shown = useRef({ model: shownModel, id: shownId });
  useEffect(() => { shown.current = { model: shownModel, id: shownId }; });
  useEffect(() => () => { shown.current = { model: '', id: null }; }, []);          // the list is closed: it shows nothing
  const gridEdits = () => (db.isDirty && db.selectedRecord ? structuredClone(db.selectedRecord) as Record<string, any> : null);
  const discardEdits = () => {
    const admin = !detailCancelRef.current;
    const draft = admin ? gridEdits() : detailDraftRef.current?.() ?? null;
    setRestoring(null);          // edits an Undo brought back are discarded too, and do not return with the record
    if (detailCancelRef.current) { detailCancelRef.current(); db.setIsDirty(false); }
    else { db.discardRecordEdits(); }
    offerUndo(draft, admin, 'were discarded');
  };
  // One key drops everything typed on the form, so the toast offers it back (live test 2027-01-01): on the form while it
  // still shows the record; gone from it, on the record's own page, as after a close.
  const offerUndo = (draft: Record<string, any> | null, admin: boolean, what: string) => {
    const { model, id } = shown.current;
    if (!draft || id == null) return;
    const undo = registerToastAction(() => {
      if (shown.current.model === model && shown.current.id === id) { setRestoring({ id: Number(id), draft, admin }); return; }
      if (windowManager) reopenWithEdits(windowManager.ensureWindow, model, Number(id), draft, `${model} ${draft.ida || `#${id}`}`);
    });
    dispatch(showToast({ message: `Edits to ${model} ${draft.ida || `#${id}`} ${what}`, type: 'warning', duration: 8000,
                         action: { id: undo, label: 'Undo' } }));
  };
  // The x of the list's tab: a form beside the list offers its own edits back (DbForm); the field grid's are the list's
  // to offer, and were lost without a word.
  const windowPath = useWindowPath();
  const beforeClose = windowManager?.beforeClose;
  const leaving = useRef(() => {});
  useEffect(() => { leaving.current = () => { if (!detailCancelRef.current) offerUndo(gridEdits(), true, 'were not saved'); }; });
  useEffect(() => (windowPath ? beforeClose?.(windowPath, () => leaving.current()) : undefined), [windowPath, beforeClose]);

  // ── Draggable splitter between list and detail panes ──
  // The saved width is from whatever window it was dragged in; in a narrower one (the form
  // parade's frame) it left the list 56px wide and the form against the left edge (Bill,
  // 2026-12-11). The list keeps 320px, enough for its toolbar to read.
  const DETAIL_MAX = 'calc(100% - 325px)';
  const [detailWidth, setDetailWidth] = useState<number>(() => {
    const saved = localStorage.getItem('db-detail-width');
    return saved ? parseInt(saved, 10) : 420;
  });
  const [splitterActive, setSplitterActive] = useState(false);
  const mainRef = useRef<HTMLDivElement>(null);

  const handleSplitterDown = useCallback((e: React.MouseEvent) => {
    e.preventDefault();
    setSplitterActive(true);
    const startX = e.clientX;
    const startWidth = detailWidth;

    const onMove = (ev: MouseEvent) => {
      const delta = startX - ev.clientX;
      const newWidth = Math.max(280, Math.min(startWidth + delta, (mainRef.current?.clientWidth || 1200) - 200));
      setDetailWidth(newWidth);
    };
    const onUp = () => {
      setSplitterActive(false);
      document.removeEventListener('mousemove', onMove);
      document.removeEventListener('mouseup', onUp);
      setDetailWidth((w) => { localStorage.setItem('db-detail-width', String(w)); return w; });
    };
    document.addEventListener('mousemove', onMove);
    document.addEventListener('mouseup', onUp);
  }, [detailWidth]);
  const navLogBuffer = useRef<{ model: string; dt: number }[]>([]);
  const navLogTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const t = themes[theme];
  const tList = themes[listTheme];
  const tDetail = themes[detailTheme];
  const baseFontSize = baseFontSizeNum;

  // Load UI config from server on mount
  useEffect(() => {
    if (!isAuthenticated) return;
    import('@/utils/contactUI').then(({ loadUIFromServer, migrateFromWcuiPrefs, getUI }) => {
      migrateFromWcuiPrefs();
      loadUIFromServer().then(() => {
        const t = getUI<string>('theme.active', 'dark');
        if (t === 'dark' || t === 'light') setTheme(t as ThemeKey);
        const active = t || 'dark';
        const fs = getUI<number>(`theme.${active}.font.size`, 14);
        if (typeof fs === 'number') setBaseFontSizeNum(fs);
      });
    });
  }, [isAuthenticated]);

  // Expose user ID for hooks that can't access Redux directly
  useEffect(() => {
    if (user?.id) {
      (window as any).__WC_USER_ID = Number(user.id);
      (window as any).__WC_USER_NAME = (user as any).name || (user as any).attention || (user as any).display_name || 'Me';
    }
  }, [user?.id]);

  // Track navigation patterns — Alice watches for coaching opportunities
  useEffect(() => {
    if (!db.selectedModel || !user?.id) return;
    navLogBuffer.current.push({ model: db.selectedModel, dt: Date.now() });
    // Flush buffer every 30 seconds (batch, not per-click)
    if (navLogTimer.current) clearTimeout(navLogTimer.current);
    navLogTimer.current = setTimeout(async () => {
      const entries = navLogBuffer.current.splice(0);
      if (!entries.length) return;
      try {
        const { manageAction } = await import('@/api/wcapi');
        await manageAction('log_user_navigation', { entries });
      } catch { /* silent */ }
    }, 30000);
  }, [db.selectedModel, user?.id]);

  // Listen for font size changes from TopBar
  useEffect(() => {
    const handler = (e: Event) => {
      const size = (e as CustomEvent).detail.size;
      setBaseFontSizeNum(size);
      const active = getUI('theme.active', 'dark');
      setUI(`theme.${active}.font.size`, size);
    };
    window.addEventListener('wc3-font-size-changed', handler);
    return () => window.removeEventListener('wc3-font-size-changed', handler);
  }, []);

  // Model filter — begins with, not contains
  const filteredModels = modelFilterText.trim()
    ? db.modelNames.filter((n) => n.toLowerCase().startsWith(modelFilterText.toLowerCase()))
    : db.modelNames;

  // Track highlighted index in model picker for keyboard navigation
  const [modelHighlight, setModelHighlight] = useState(0);

  // Reset highlight when filter changes
  React.useEffect(() => { setModelHighlight(0); }, [modelFilterText]);

  // inputStyle removed — use className="db-input" or "db-search" instead

  // Add Record — one path for the list toolbar, the detail toolbar and Cmd+N. `new` makes the
  // record on the server (the model's Setting defaults, then its hooks, marked config.is_new)
  // and hands it back; selecting its id opens it in db.detail, in the current view's form.
  const addRecord = useCallback(async () => {
    if (!mayAdd) return;
    try {
      const { newRecord } = await import('@/api/wcapi');
      const made = await newRecord(db.selectedModel);
      // Made, and not theirs to open until it is published: said, and nothing selected that would read "not found".
      if (made?.not_published) { dispatch(showToast({ message: made.not_published, type: 'info' })); return; }
      if (made?.id) { db.fetchRecords(); db.setSelectedId(numId(made.id)); }
    } catch (err: any) {
      console.error('[AddRecord] error:', err);
      alert('Add failed: ' + (err?.message || JSON.stringify(err)));
    }
  }, [mayAdd, db.selectedModel, db.fetchRecords, db.setSelectedId, dispatch]);

  // Keyboard shortcuts
  React.useEffect(() => {
    if (!inFront) return;                       // a list kept behind another window does not answer its keys
    const handler = (e: KeyboardEvent) => {
      const mod = e.metaKey || e.ctrlKey;
      // Don't intercept when typing in inputs/textareas
      const tag = (e.target as HTMLElement)?.tagName;
      const isInput = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT';

      // Cmd+Shift+M = model picker (always)
      if (mod && e.shiftKey && e.key.toLowerCase() === 'm') {
        e.preventDefault();
        setShowModelPicker((p) => { const next = !p; if (next) setTimeout(() => modelInputRef.current?.focus(), 50); return next; });
        return;
      }
      // Cmd+P = reports/print (always)
      if (mod && e.key.toLowerCase() === 'p') {
        e.preventDefault();
        e.stopPropagation();
        setShowReportsDialog(db.selectedId ? 'detail' : 'list');
        return;
      }

      // Detail shortcuts — only when not in an input
      if (isInput) return;

      // Escape = cancel / close detail pane
      if (e.key === 'Escape') {
        if (db.selectedRecord) {
          e.preventDefault();
          db.setIsDirty(false);
          db.setSelectedId(null);
          db.setSelectedRecord(null);
        }
        return;
      }
      // Cmd+S = save
      if (mod && e.key.toLowerCase() === 's') {
        e.preventDefault();
        e.stopPropagation();
        if (detailSaveRef.current) { detailSaveRef.current(); }
        else if (db.isDirty) { db.handleSaveRecord(); }
        return;
      }
      // Cmd+N = add new record
      if (mod && e.key.toLowerCase() === 'n') {
        e.preventDefault();
        e.stopPropagation();
        addRecord();
        return;
      }
      // Cmd+Z = discard changes (only when dirty, not in input)
      if (mod && e.key.toLowerCase() === 'z' && !e.shiftKey) {
        if (db.isDirty || detailIsEditing) {
          e.preventDefault();
          discardEdits();
        }
        return;
      }
    };
    window.addEventListener('keydown', handler, true);
    return () => window.removeEventListener('keydown', handler, true);
  }, [db.selectedId, db.selectedRecord, db.isDirty, detailIsEditing, addRecord, inFront]);

  // Build fieldSpecs map from listFieldSpecs for DataGrid formatting
  const fieldSpecsMap = useMemo(() => {
    const m: Record<string, FieldSpec> = {};
    db.listFieldSpecs.forEach((s) => { m[s.field] = s; });
    return m;
  }, [db.listFieldSpecs]);

  // Item thumbnail column — inject into list when viewing items
  const itemRichColumns = useMemo((): import('@/components/common/DataGrid').RichColumn[] | undefined => {
    if (db.selectedModel !== 'item') return undefined;
    return [
      {
        name: '',
        field: '_tn',
        width: '36px',
        sortable: false,
        cell: (row: any) => {
          const ida = row.ida || row.ida_item || '';
          if (!ida) return null;
          return React.createElement(ItemImage, {
            ida,
            size: 'tn',
            style: { width: 28, height: 28, objectFit: 'cover', borderRadius: 3 },
            loading: 'lazy',
          });
        },
      },
      ...db.visibleListFields.map((f: string) => ({ name: f, field: f, sortable: true })),
    ];
  }, [db.selectedModel, db.visibleListFields]);

  // Context menu: delete column
  const handleDeleteColumn = useCallback((field: string) => {
    const updated = db.listFieldSpecs.filter((s) => s.field !== field);
    db.updateListLayout(updated);
  }, [db.listFieldSpecs, db.updateListLayout]);

  // Context menu: add column at position
  const handleAddColumn = useCallback((field: string, atIndex: number) => {
    const updated = [...db.listFieldSpecs];
    updated.splice(atIndex, 0, { field, visible: true });
    db.updateListLayout(updated);
  }, [db.listFieldSpecs, db.updateListLayout]);

  // Context menu: save current layout
  const handleSaveLayout = useCallback(() => {
    const name = db.activeViewName || 'default';
    db.saveView(name, db.listFieldSpecs, 'list');
  }, [db.activeViewName, db.listFieldSpecs, db.saveView]);

  // Context menu: save as new layout
  const handleSaveLayoutAs = useCallback(() => {
    const name = prompt('Layout name:');
    if (name?.trim()) db.saveView(name.trim(), db.listFieldSpecs, 'list');
  }, [db.listFieldSpecs, db.saveView]);

  // Context menu: load named view
  const handleLoadView = useCallback((viewName: string) => {
    const v = db.savedViews.find((sv) => sv.name === viewName);
    if (v) db.loadView(v);
  }, [db.savedViews, db.loadView]);

  /** Delete what a workflow made while it is the record shown. The pane goes back to the list's own record. */
  const deleteMade = async (document: MadeDocument) => {
    const name = `${document.model} ${detailIda || `#${document.id}`}`;
    if (!askTwice(name, name)) return;
    if (!await deleteFromPage(document.model, document.id, name, (toast) => dispatch(showToast(toast)))) return;
    setConverted(null);
    db.fetchRecords();
  };

  /** A report that acts on this list rather than printing it. */
  const runListAction = async (report: ReportRecord) => {
    const config = report.config as any || {};
    if (config.action === 'open_dedup_panel') {
      setShowReportsDialog(null);
      setShowDedup(true);
      // Load dedup records into the list
      try {
        const { manageAction } = await import('@/api/wcapi');
        const res = await manageAction('find_duplicates', {
          model: db.selectedModel,
          match_fields: config.match_fields || ['name_first+name_last'],
          limit: 500,
        }) as any;
        const groups = res?.groups || [];
        const records = groups.flatMap((g: any) =>
          g.records.map((r: any) => ({ id: r.id, ida: r.ida, ...r.fields }))
        );
        db.setRecords(records);
        db.setTotalRecords(records.length);
      } catch { /* no-op */ }
    } else if (config.action === 'normalize_phones') {
      setShowReportsDialog(null);
      const { manageAction } = await import('@/api/wcapi');
      const res = await manageAction('normalize_phones', { default_country: 'US' });
      alert(JSON.stringify(res, null, 2));
      db.fetchRecords();
    } else if (config.action === 'email_quality_scan') {
      setShowReportsDialog(null);
      const { manageAction } = await import('@/api/wcapi');
      const res = await manageAction('email_quality_scan', {});
      alert(JSON.stringify(res, null, 2));
      db.fetchRecords();
    } else if (actsOnSelection(config.action)) {
      // The rows picked, or the open record. Omitted rows are picked to be left out, so they are never sent.
      const ids = showReportsDialog === 'detail' ? (shownId ? [shownId] : [])
        : db.subsetMode === 'omit' ? [] : Array.from(db.selectedRowIds);
      setShowReportsDialog(null);
      const model = showReportsDialog === 'detail' ? shownModel : db.selectedModel;
      const openIsSent = model === shownModel && ids.some((id) => id === shownId);
      const said = await runOnSelection(report, model, ids, undefined, openIsSent ? saveEdits : undefined);
      if (!said) return;
      if (config.action === EMAIL_DOCUMENTS && said.ran) {
        alert(said.message);                 // one line for each document: read, then closed
        db.fetchRecords();
      } else {
        dispatch(showToast({ message: said.message, type: said.type }));
      }
    } else if (config.action === 'markdown_template' || (report.output_type || '').toLowerCase() === 'merge') {
      setShowReportsDialog(null);
      setMdTemplateContent(config.template || config.template_content || `# ${report.name}\n\n`);
      setMdTemplateName(report.name || '');
      try {
        if (showReportsDialog === 'list') setMdTemplateRows((await readPrintedList(db)).rows);
        else setMdTemplateRecord(await readShown());
      } catch (e: any) {
        dispatch(showToast({ message: `${report.name} did not open: ${e?.response?.data?.message || e?.message || e}`, type: 'error' }));
        return;
      }
      setShowMarkdownTemplate(showReportsDialog);
    }
  };

  return (
    <>
    <div data-wc="databrowser" className="db-root" data-zone="db | .db-root | DataBrowser.tsx" data-theme={theme} style={{ fontSize: baseFontSize, ['--db-font-size' as any]: `${baseFontSize}px` }}>

      {/* ═══ Header — model picker + search + date range + who ═══ */}
      <header data-wc="db-header" className="db-header" data-zone="db.header | .db-header | DataBrowser.tsx">
        <button data-wc="db-model-picker" className="db-btn db-model-picker-btn"
          onClick={(e) => {
            if (e.shiftKey) { e.preventDefault(); e.stopPropagation(); setShowSchemaTree(s => !s); return; }
            setShowModelPicker((p) => { const n = !p; if (n) setTimeout(() => modelInputRef.current?.focus(), 50); return n; });
          }}
          onMouseDown={(e) => { if (e.shiftKey) { e.preventDefault(); } }}
          title="Cmd/Ctrl+Shift+M · Shift+click: JSON schema">{db.modelLabel}</button>
        <input data-wc="db-search" className="db-search" type="text" placeholder="Search records..." value={db.searchTerm} onChange={(e) => db.setSearchTerm(e.target.value)} />

        {/* Date range */}
        <input type="date" className="db-date-input" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} title={`From: ${db.periodField}`} />
        <input type="date" className="db-date-input" value={dateTo} onChange={(e) => setDateTo(e.target.value)} title={`To: ${db.periodField}`} />

        {/* Date presets */}
        <select className="db-date-preset" value="" onChange={(e) => { if (e.target.value) setDatePreset(e.target.value); e.target.value = ''; }} title="Date presets">
          <option value="">Range...</option>
          <option value="today">Today</option>
          <option value="yesterday">Yesterday</option>
          <option value="tomorrow">Tomorrow</option>
          <option disabled>──────</option>
          <option value="this_week">This Week</option>
          <option value="this_month">This Month</option>
          <option value="this_quarter">This Quarter</option>
          <option value="ytd">YTD</option>
          <option disabled>──────</option>
          <option value="next_7">Next 7 Days</option>
          <option value="next_30">Next 30 Days</option>
          <option value="next_90">Next 90 Days</option>
          <option disabled>──────</option>
          <option value="clear">Clear</option>
        </select>

        {/* Who (staff filter) */}
        <select className="db-who-filter" value={staffFilter} onChange={(e) => setStaffFilter(e.target.value ? Number(e.target.value) : '')} title="Filter by staff">
          <option value="">All</option>
          {staffList.map((s) => (
            <option key={s.id} value={s.id}>{s.name}</option>
          ))}
        </select>

        {/* Clear filters */}
        {(dateFrom || dateTo || staffFilter) && (
          <button className="db-btn db-clear-filters" onClick={() => setDatePreset('clear')} title="Clear date range and who filter">×</button>
        )}
      </header>

      {/* Model picker */}
      {showModelPicker && (
        <div className="db-model-picker-panel">
          <div className="db-model-picker-col">
            <input ref={modelInputRef} className="db-input" type="text" placeholder="Type to filter (begins with)..." value={modelFilterText}
              onChange={(e) => setModelFilterText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Escape') { setShowModelPicker(false); setModelFilterText(''); }
                if (e.key === 'ArrowDown') { e.preventDefault(); setModelHighlight((h) => Math.min(h + 1, filteredModels.length - 1)); }
                if (e.key === 'ArrowUp') { e.preventDefault(); setModelHighlight((h) => Math.max(h - 1, 0)); }
                if (e.key === 'Enter' && filteredModels.length) { db.handleSelectModel(filteredModels[modelHighlight]); setShowModelPicker(false); setModelFilterText(''); }
              }}
              autoFocus />
            <div className="db-model-picker-list" ref={modelSelectRef as any}>
              {filteredModels.map((n, i) => (
                <div key={n}
                  className={`db-model-picker-item ${i === modelHighlight ? 'db-row--active' : n === db.selectedModel ? 'db-model-picker-item--current' : ''}`}
                  onClick={() => { db.handleSelectModel(n); setShowModelPicker(false); setModelFilterText(''); }}
                  onMouseEnter={() => setModelHighlight(i)}
                  ref={i === modelHighlight ? (el) => el?.scrollIntoView({ block: 'nearest' }) : undefined}>
                  {n}
                </div>
              ))}
            </div>
            <div className="db-model-count">{filteredModels.length}/{db.modelNames.length} · Cmd/Ctrl+Shift+M</div>
          </div>
        </div>
      )}

      {/* JSON Schema Tree — shift-click model name */}
      {showSchemaTree && (
        <div className="db-model-picker-panel" style={{ width: '70%', maxWidth: 'none', padding: 12, maxHeight: '80vh', overflowY: 'auto' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
            <span style={{ fontSize: 13, fontWeight: 600 }}>JSON Envelope Schema — {db.modelLabel}</span>
            <div style={{ display: 'flex', gap: 8 }}>
              <a href="/json-schema" target="_blank" rel="noopener" style={{ fontSize: 11, color: '#2563eb', textDecoration: 'none' }}>Print Reference ↗</a>
              <button className="db-btn" onClick={() => setShowSchemaTree(false)} style={{ fontSize: 11 }}>✕ Close</button>
            </div>
          </div>
          <JsonSchemaTree modelName={db.selectedModel} />
        </div>
      )}

      {/* Save layout */}
      {showSaveDialog && (
        <div className="db-save-dialog-bar">
          <span className="db-save-dialog-label">Save Layout:</span>
          <input className="db-input db-save-dialog-input" type="text" value={saveLayoutName} onChange={(e) => setSaveLayoutName(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter' && saveLayoutName.trim()) { db.saveView(saveLayoutName); setShowSaveDialog(false); } if (e.key === 'Escape') setShowSaveDialog(false); }}
            autoFocus placeholder="Layout name..." />
          <Btn variant="save" small onClick={() => { db.saveView(saveLayoutName); setShowSaveDialog(false); }} disabled={!saveLayoutName.trim()}>Save</Btn>
          <Btn small onClick={() => setShowSaveDialog(false)}>Cancel</Btn>
        </div>
      )}

      {/* ═══ Unified Toolbar Row — list icons left, detail icons right ═══ */}
      <div className="db-toolbar-row" data-zone="db.toolbar | .db-toolbar-row | DataBrowser.tsx">
        {/* List toolbar */}
        <div data-wc="db-list-toolbar" className="db-list-toolbar" data-zone="db.ListToolbar | .db-list-toolbar | DataBrowser.tsx" style={{ gap: 4, flex: 1 }}>
          <ToolbarIcon action={TB.filter} title="Filter" active={showFilters} onClick={() => setShowFilters(!showFilters)} />
          <ToolbarIcon action={TB.showAll} title="Show All (Shift+click clears selection)" onClick={(e) => {
            if (e?.shiftKey) { db.setSelectedRowIds(new Set()); }
            db.setSubsetMode('all'); db.setSearchTerm('');
          }} />
          <ToolbarIcon action={TB.showSubset} title="Show Selected" active={db.subsetMode === 'show'} onClick={() => db.setSubsetMode(db.subsetMode === 'show' ? 'all' : 'show')} />
          <ToolbarIcon action={TB.omit} title="Omit Selected" active={db.subsetMode === 'omit'} onClick={() => db.setSubsetMode(db.subsetMode === 'omit' ? 'all' : 'omit')} />
          <ToolbarIcon action={TB.print} title="Reports" onClick={() => setShowReportsDialog(db.selectedId ? 'detail' : 'list')} />
          {/* Apply to Selection — bulk set field values on selected rows */}
          {mayChange && db.selectedRowIds.size > 0 && (
            <select
              className="db-apply-select"
              value=""
              title={`Apply to ${db.selectedRowIds.size} selected records`}
              onChange={async (e) => {
                const val = e.target.value;
                e.target.value = '';
                if (!val) return;
                const [field, ...rest] = val.split(':');
                const newValue = rest.join(':');

                if (field === '__reassign_project__') {
                  setShowReassignDialog(true);
                  return;
                }

                if (field === '__publish__') {
                  // item~publish on each selected item; one published already is said apart ("1 already published"),
                  // as the item's own Workflow says it; a refusal is listed.
                  const count = db.selectedRowIds.size;
                  if (!confirm(`Publish ${count} selected ${count === 1 ? 'item' : 'items'}? Everyone whose role reads items then sees them.`)) return;
                  await onSelection(Array.from(db.selectedRowIds), labelsOf(db.records), 'published',
                    (rid) => callCommand('item', rid, 'publish', {}), (toast) => dispatch(showToast(toast)), '',
                    (result) => (result as { already_published?: boolean } | null)?.already_published === true);
                  db.fetchRecords();
                  return;
                }

                if (field === '__set_field__') {
                  const fieldName = prompt('Field name:');
                  if (!fieldName) return;
                  const fieldValue = prompt(`New value for "${fieldName}" on ${db.selectedRowIds.size} records:`);
                  if (fieldValue === null) return;
                  await applyToSelection(fieldName, fieldValue, fieldValue);
                  return;
                }

                const shown = labelOfValue(selectOptionsOf(db.fieldBehaviors[field]), newValue);
                if (!confirm(`Set ${field} = "${shown}" on ${db.selectedRowIds.size} selected records?`)) return;
                await applyToSelection(field, newValue, shown);
              }}
            >
              <option value="">Apply to {db.selectedRowIds.size}...</option>
              {Object.entries(db.fieldBehaviors)
                .filter(([, beh]) => beh.type === 'select' && beh.options?.length)
                .map(([field, beh]) => (
                  <optgroup key={field} label={field}>
                    {selectOptionsOf(beh)?.map((o) => (
                      <option key={o.value} value={`${field}:${o.value}`}>{o.label}</option>
                    ))}
                  </optgroup>
                ))
              }
              {!Object.values(db.fieldBehaviors).some((b: any) => b.type === 'select' && b.options?.length) && (
                <optgroup label="status">
                  <option value="status:open">open</option>
                  <option value="status:in-progress">in-progress</option>
                  <option value="status:complete">complete</option>
                  <option value="status:on-hold">on-hold</option>
                  <option value="status:cancelled">cancelled</option>
                </optgroup>
              )}
              <optgroup label="Custom">
                {db.selectedModel === 'item' && isPublisherLogin(user) && <option value="__publish__:1">Publish</option>}
                <option value="__reassign_project__:1">Reassign to Project...</option>
                <option value="__set_field__">Set any field...</option>
              </optgroup>
            </select>
          )}
          {mayDelete(db.selectedModel) && db.selectedRowIds.size > 0 && <ToolbarIcon action={TB.deleteSelection} danger title="Delete Selected" onClick={async () => {
            const ids = Array.from(db.selectedRowIds);
            const n = ids.length;
            if (n > 0 && askTwice(`${n} selected ${db.modelLabel} records`, `${n} records`)) {
              const { deleteRecord: dr } = await import('@/api/wcapi');
              // How many went, and each one the server refused with its own sentence (a journalized invoice says how it is reversed).
              await onSelection(ids, labelsOf(db.records), 'deleted', (rid) => dr(db.selectedModel, rid), (toast) => dispatch(showToast(toast)));
              db.setSelectedRowIds(new Set());
              db.setSelectedId(null);
              db.setSelectedRecord(null);
              db.fetchRecords();
            }
          }} />}
          <span className="db-separator">|</span>
          <select
            className="db-layout-select"
            value={db.activeViewName || ''}
            title={db.workbenchSettingId ? `Setting #${db.workbenchSettingId}` : 'Layout'}
            onChange={(e) => {
              const name = e.target.value;
              if (name === '__list_order__') { setShowLayoutDialog('list'); return; }
              if (name === '__detail_order__') { setShowLayoutDialog('detail'); return; }
              if (name === '__save__') { db.saveView(db.activeViewName || 'default', db.listFieldSpecs, 'list'); return; }
              if (name === '__save_new__') { setShowSaveDialog(true); setSaveLayoutName(''); return; }
              if (name === '__reset__') { db.resetLayout(); return; }
              const v = db.savedViews.find(sv => sv.name === name);
              if (v) db.loadView(v);
            }}
          >
            <option value="">Layout...</option>
            {db.savedViews.map(v => (
              <option key={v.name} value={v.name}>{v.name}</option>
            ))}
            <option disabled>──────</option>
            <option value="__list_order__">List Order...</option>
            <option value="__detail_order__">Detail Order...</option>
            <option disabled>──────</option>
            <option value="__save__">Save</option>
            <option value="__save_new__">Save As New...</option>
            <option value="__reset__">Reset to Default</option>
          </select>
          <Btn small variant="ghost" onClick={() => setShowRelatedDialog('list')}>Related</Btn>
          <span className="db-separator">|</span>
          <Btn small variant="ghost" onClick={() => setShowReassignDialog(true)}>
            Reassign{db.selectedRowIds.size > 0 ? ` (${db.selectedRowIds.size})` : ''}
          </Btn>
          {mayAdd && <ToolbarIcon action={TB.addRecord} title={`Add ${db.modelLabel || 'Record'} (⌘N)`} onClick={() => addRecord()} />}
          {editInListOffered && (
            <label data-wc="db-edit-in-list" className={`db-edit-in-list${editInList ? ' db-edit-in-list--on' : ''}`}
              title="Double-click a cell to edit it; each change saves when you leave the cell. Enter: down, Tab: right, Esc: cancel.">
              <input type="checkbox" checked={editInList} onChange={(e) => setEditInList(e.target.checked)} />
              {editInList ? 'editing in list' : 'edit in list'}
            </label>
          )}
          {dropped && (
            <span className="db-dropped" role="status" data-wc="db-dropped">
              Changes to #{dropped.id} discarded
              <button type="button" onClick={() => {
                setRestoring(dropped); setDropped(null);
                db.setSelectedRowIds(new Set([dropped.id])); db.setSelectedId(dropped.id);
              }}>Undo</button>
            </span>
          )}
          <span className="db-spacer" />
          <span className="db-pagination-info">{db.totalRecords}</span>
          <Btn small variant="ghost" disabled={db.page === 0} onClick={() => db.setPage((p) => p - 1)}>←</Btn>
          <span className="db-pagination-info">{db.page + 1}/{db.totalPages}</span>
          <Btn small variant="ghost" disabled={db.page >= db.totalPages - 1} onClick={() => db.setPage((p) => p + 1)}>→</Btn>
        </div>

        {/* Detail toolbar — shown when record selected or list empty */}
        {(db.selectedRecord || (db.selectedModel && db.totalRecords === 0 && !db.recordsLoading)) && (
          <>
            <div className="db-toolbar-divider" />
            <div data-wc="db-detail-toolbar" className="db-list-toolbar" data-zone="db.DetailToolbar | .db-detail-toolbar | DataBrowser.tsx" style={{ gap: 4, width: detailWidth, maxWidth: DETAIL_MAX, flexShrink: 0 }}>
              {mayAdd && <ToolbarIcon action={TB.addRecord} title="Add New Record" onClick={() => addRecord()} />}
              <ToolbarIcon action={TB.save} title="Save" disabled={!detailIsEditing && !db.isDirty} onClick={() => {
                if (detailSaveRef.current) { detailSaveRef.current(); }
                else { db.handleSaveRecord(); }
              }} />
              <ToolbarIcon action={TB.discard} title="Discard Changes" disabled={!detailIsEditing && !db.isDirty} onClick={discardEdits} />
              <ToolbarIcon action={TB.cancel} title="Cancel / Close Record" onClick={() => {
                db.setIsDirty(false);
                db.setSelectedId(null);
                db.setSelectedRecord(null);
              }} />
              <ToolbarIcon action={TB.print} title="Report / Print" disabled={!shownId} onClick={() => setShowReportsDialog('detail')} />
              <WorkflowSelect modelName={shownModel}
                              record={made ? { id: made.id } : db.selectedRecord}
                              mayEdit={detailMayEdit}
                              onSaveFirst={saveEdits}
                              onRefresh={() => detailRefreshRef.current?.()}
                              onComplete={(result: any) => {
                                const target = madeDocument(result);
                                if (target) setConverted(target);
                                db.fetchRecords();
                              }} />
              <select
                className="db-apply-select"
                value={db.activeViewName || ''}
                title="Detail Layout"
                onChange={(e) => {
                  const name = e.target.value;
                  if (name === '__detail_order__') { setShowLayoutDialog('detail'); return; }
                  if (name === '__list_order__') { setShowLayoutDialog('list'); return; }
                  if (name === '__save__') { db.saveView(db.activeViewName || 'default', db.detailFieldSpecs, 'detail'); return; }
                  if (name === '__save_new__') { setShowSaveDialog(true); setSaveLayoutName(''); return; }
                  if (name === '__reset__') { db.resetLayout(); return; }
                  const v = db.savedViews.find(sv => sv.name === name);
                  if (v) db.loadView(v);
                }}
              >
                <option value="">Layout...</option>
                {db.savedViews.map(v => (
                  <option key={v.name} value={v.name}>{v.name}</option>
                ))}
                <option disabled>──────</option>
                <option value="__detail_order__">Detail Order...</option>
                <option value="__list_order__">List Order...</option>
                <option disabled>──────</option>
                <option value="__save__">Save</option>
                <option value="__save_new__">Save As New...</option>
                <option value="__reset__">Reset to Default</option>
              </select>
              {shownId && <span className="db-detail-id">#{shownId}</span>}
              {db.isDirty && <span className="db-unsaved-badge">UNSAVED</span>}
              {mayDelete(shownModel) && <ToolbarIcon action={TB.deleteRecord} danger title="Delete Record" disabled={!shownId} onClick={() => {
                if (made) { void deleteMade(made); }
                else if (detailDeleteRef.current) { detailDeleteRef.current(); }
                else if (db.selectedId) { db.handleDeleteRecord(); }
              }} />}
            </div>
          </>
        )}
      </div>

      {/* ═══ Query Builder Panel ═══ */}
      {showFilters && (
        <QueryBuilderPanel
          fields={db.allFields}
          fieldBehaviors={db.fieldBehaviors}
          model={db.selectedModel}
          onExecute={(filters) => setQueryFilters(Object.keys(filters).length > 0 ? filters : null)}
          onClear={() => setQueryFilters(null)}
        />
      )}

      {/* ═══ Two-pane body ═══ */}
      <div className="db-main" ref={mainRef}>

        {/* List pane */}
        <div data-wc="db-list-pane" className="db-list-pane" data-zone="db.list | .db-list-pane | DataBrowser.tsx" data-theme={listTheme}>
          {db.recordsLoading && <div className="db-status-msg">Loading...</div>}
          {db.recordsError && <div className="db-status-msg db-status-msg--error">{db.recordsError}</div>}
          {/* The grid holds the filter boxes: it stays while a column filter refetches. */}
          {(!db.recordsLoading || db.columnsFiltered) && (
            <DataGrid
              key={db.selectedModel}
              records={db.displayRecords}
              columns={itemRichColumns ? itemRichColumns.map(c => c.name) : db.visibleListFields}
              richColumns={itemRichColumns}
              colWidths={{ ...db.specWidths, ...db.colWidths }}
              fieldSpecs={fieldSpecsMap}
              fieldBehaviors={db.fieldBehaviors}
              formatting={db.modelFormatting}
              selectedId={db.selectedId}
              selectedRowIds={db.selectedRowIds}
              sort={db.sort}
              hideToolbar
              externalShowFilters={showFilters}
              externalShowDupes={false}
              onFilterChange={db.filterColumns}
              onSelectRecord={(id) => {
                // Both modes: select record — right panel renders db.detail (Admin) or ui.json (App)
                db.setSelectedId(id); db.setIsDirty(false);
              }}
              onSelectRows={(ids, moved) => {
                db.setSelectedRowIds(ids);
                // An open form follows a plain click or arrow key, dropping unsaved edits (Bill,
                // 2026-10-31); a closed one stays closed — selecting never opens it.
                if (moved != null && db.selectedId != null && moved !== db.selectedId) {
                  const admin = isStaff && (viewPref === 'detail' || !APP_DETAIL_COMPONENTS[db.selectedModel]);
                  const draft = admin ? (db.isDirty && db.selectedRecord ? structuredClone(db.selectedRecord) : null)
                    : detailDraftRef.current?.() ?? null;
                  setDropped(draft ? { id: db.selectedId, draft, admin } : null);
                  setRestoring(null);
                  db.setIsDirty(false); db.setSelectedId(moved);
                }
              }}
              onOpenWindow={(row) => {
                // Option-double-click: the record in a browser window of its own (Bill, 2026-10-31).
                // Statement lines have no detail view — users look at their statement
                if (db.selectedModel === 'statement_line') return;
                const id = typeof row?.id === 'number' ? row.id : Number(row?.id);
                if (!id) return;
                const route = APP_DETAIL_ROUTES[db.selectedModel];
                // Its own browser window, not a tab; the same record again comes to the front.
                if (route) { window.open(`${route}/${id}`, `${db.selectedModel}-${id}`, 'popup,width=1200,height=850'); }
              }}
              onToggleRow={db.toggleRow}
              onSelectAll={db.selectAllRows}
              onClearSelection={() => db.setSelectedRowIds(new Set())}
              onCellClick={handleCellClick}
              onSort={(field) => db.handleSort(field)}
              canSort={db.canSort}
              canFilter={db.canFilter}
              onColumnDrop={db.handleColumnDrop}
              onResizeStart={db.handleResizeStart}
              onWidthClick={db.handleWidthClick}
              editInList={editInList}
              fieldEditable={(f) => db.canSave(f) && !COPIED_NAMES.has(f)}
              onCellEdit={async (rid, field, value) => {
                const { saveRecord } = await import('@/api/wcapi');
                try {
                  await saveRecord(db.selectedModel, { id: rid, [field]: value });
                } catch (e: any) {
                  // The server's reason, said where the user is looking (coach, don't drop).
                  const d = e?.response?.data;
                  const why = d?.message || d?.error?.details || d?.detail || e?.message || String(e);
                  const text = typeof why === 'string' ? why : Array.isArray(why) ? why.join('; ') : JSON.stringify(why);
                  dispatch(showToast({ message: `Not saved — ${text}`, type: 'error' }));
                  throw new Error(text);
                }
                db.fetchRecords();
                // The same record open in the form shows the new value, unless it holds edits of its own.
                if (rid === db.selectedId && !db.isDirty) db.setSelectedId(rid);
              }}
              numId={numId}
              theme={tList}
              fontSize={baseFontSize}
              /* Column context menu — wc2 right-click pattern */
              allFields={db.allFields}
              namedViews={db.savedViews}
              onDeleteColumn={handleDeleteColumn}
              onAddColumn={handleAddColumn}
              onSaveLayout={handleSaveLayout}
              onSaveLayoutAs={handleSaveLayoutAs}
              onLoadView={handleLoadView}
            />
          )}
        </div>

        {/* Draggable splitter */}
        {(showDedup || (!showDedup && (db.selectedRecord || (db.selectedModel && db.totalRecords === 0 && !db.recordsLoading)))) && (
          <div className={`db-splitter${splitterActive ? ' db-splitter--active' : ''}`} onMouseDown={handleSplitterDown} />
        )}

        {/* Dedup panel — replaces detail pane when active */}
        {showDedup && db.selectedModel && (
          <div className="db-detail-pane db-detail-pane--app" style={{ width: detailWidth, maxWidth: DETAIL_MAX }}>
            <DedupPanel
              model={db.selectedModel}
              onMergeComplete={async () => {
                // Refresh the list from fresh dedup scan
                try {
                  const { manageAction } = await import('@/api/wcapi');
                  const res = await manageAction('find_duplicates', { model: db.selectedModel, match_fields: ['name_first+name_last'], limit: 500 }) as any;
                  const groups = res?.groups || [];
                  const records = groups.flatMap((g: any) =>
                    g.records.map((r: any) => ({ id: r.id, ida: r.ida, ...r.fields }))
                  );
                  db.setRecords(records);
                  db.setTotalRecords(records.length);
                } catch { db.fetchRecords(); }
              }}
              onClose={() => { setShowDedup(false); db.fetchRecords(); }}
            />
          </div>
        )}

        {/* Detail pane — show when record selected OR when list is empty (so Add button is accessible) */}
        {!showDedup && (db.selectedRecord || (db.selectedModel && db.totalRecords === 0 && !db.recordsLoading)) && (() => {
          // VIEW: use source model for detail rendering
          const isViewSource = !!(db.selectedRecord as any)?._viewSource;
          const detailModel = made?.model
            ?? (isViewSource ? (db.selectedRecord as any)._sourceModel || db.selectedModel : db.selectedModel);
          const detailId = made?.id
            ?? (isViewSource ? (db.selectedRecord as any)._sourceId || db.selectedId : db.selectedId);
          const AppDetailComponent = formOf(detailModel);
          return (
        <div data-wc="db-detail-pane" data-zone="db.detail | .db-detail-pane | DataBrowser.tsx" data-theme={detailTheme} className={`db-detail-pane ${AppDetailComponent ? 'db-detail-pane--app' : ''}`} style={{ width: detailWidth, maxWidth: DETAIL_MAX, fontSize: baseFontSize }}>
          {/* Glass detail toolbar removed — DetailToolbar in each ui.json component is the single source */}
          <div className="db-detail-body">
            {/* TouchBar — phone/email/text icons for contact-linked records */}
            {db.selectedRecord && detailId && TOUCH_MODELS.has(detailModel) && (
              <TouchBar
                model={detailModel}
                record={db.selectedRecord}
                recordId={detailId}
                theme={tDetail}
                fontSize={baseFontSize}
                touchPrefs={(user as any)?.config?.touch}
              />
            )}
            {/* App mode: render the model's Detail.tsx component inline */}
            {AppDetailComponent && detailId ? (
              <React.Suspense fallback={<div className="db-loading-fallback">Loading...</div>}>
                <AppDetailComponent
                  key={made ? `${made.model}:${made.id}` : undefined}
                  modeProp={isViewSource ? "view" : "edit"}
                  recordId={detailId}
                  id={detailId}
                  modelName={detailModel}
                  dataProp={made ? undefined : db.selectedRecord}
                  hideBreadcrumb
                  inline
                  onSaved={() => db.fetchRecords()}
                  onRegisterDraft={registerDraft}
                  draft={restoring && !restoring.admin && restoring.id === detailId ? restoring.draft : null}
                  onDraftTaken={draftTaken}
                  onCancelInline={() => { db.setSelectedId(null); }}
                  onRegisterActions={(actions: { save?: () => void; saveEdits?: () => Promise<boolean>; refresh?: () => void; cancel?: () => void; addNew?: () => void; delete?: () => void; mayEdit?: boolean; ida?: string }) => {
                    detailSaveRef.current = actions.save || null;
                    detailCancelRef.current = actions.cancel || null;
                    detailSaveEditsRef.current = actions.saveEdits || null;
                    detailRefreshRef.current = actions.refresh || null;
                    detailDeleteRef.current = actions.delete || null;
                    setDetailMayEdit(actions.mayEdit);
                    setDetailIda(actions.ida);
                  }}
                  onEditStateChange={(editing: boolean) => setDetailIsEditing(editing)}
                />
              </React.Suspense>
            ) : db.selectedRecord && isStaff ? (
              /* Detail (db.detail): the field grid — staff only, an always rule */
              <>
              {/* Item image — upper right in admin detail */}
              {detailModel === 'item' && db.selectedRecord.ida && (
                <div style={{ float: 'right', margin: '0 0 8px 12px' }}>
                  <ItemImage
                    ida={String(db.selectedRecord.ida)}
                    size="md"
                    alt={String(db.selectedRecord.ida)}
                    style={{ maxWidth: 200, maxHeight: 200, objectFit: 'contain', borderRadius: 4, display: 'block' }}
                  />
                </div>
              )}
              {/* metadata, prefs, config and refs are drawn once, in the JSON panel below the
                  model's own fields (Bill, 2026-11-26: they showed twice, here and in the panel;
                  "canonical fields and model specific jsons at the top ... with .refs, .prefs,
                  metadata and config below"). */}
              <GroupedDetailFields
                fields={db.visibleDetailFields.filter((f) => !['metadata', 'prefs', 'config', 'refs'].includes(f))}
                record={db.selectedRecord}
                fieldGroups={db.activeViewName === 'flat' ? [] : db.fieldGroups}
                collapsedKeys={db.currentCollapsed}
                onToggleGroup={db.toggleFieldGroup}
                fieldBehaviors={db.fieldBehaviors}
                leafDeclarations={db.leafDeclarations}
                detailFieldSpecs={db.detailFieldSpecs}
                detailRowSizes={db.detailRowSizes}
                validationErrors={db.validationErrors}
                updateField={db.updateField}
                canSave={db.canSave}
                fontSize={baseFontSize}
                theme={tDetail}
              />
              </>
            ) : null}

            {/* SpawnLinks removed — replaced by + link tab in standard panels */}

            {/* Related models render as LinkedRecordsPanels via refs.links — no generic panel */}

            {/* A report's recent uses, read-only (the server keeps metadata.used). */}
            {db.selectedRecord && detailModel === 'report' && (
              <ReportUses record={db.selectedRecord as Record<string, any>} />
            )}

            {/* JSON envelope panel — tree editors for metadata, prefs, config, refs: part of the
                detail (staff only); a form has its own json_tree. */}
            {!AppDetailComponent && isStaff && db.selectedRecord && (
              <JsonEnvelopePanel
                record={db.selectedRecord as Record<string, any>}
                onChange={(field, value) => db.updateField(field, value)}
                modelName={db.selectedModel}
                recordId={db.selectedId ?? undefined}
                jsonExpert={!!(user as any)?.prefs?.staff?.json_expert}
                fontSize={baseFontSize}
              />
            )}


            {/* Match candidates panel — full detail cards for each candidate */}
            <MatchCandidatesPanel
              selectedRecord={db.selectedRecord}
              selectedId={db.selectedId}
              selectedModel={db.selectedModel}
              visibleFields={db.visibleDetailFields}
              fieldBehaviors={db.fieldBehaviors}
              detailFieldSpecs={db.detailFieldSpecs}
              detailRowSizes={db.detailRowSizes}
              theme={t}
              fontSize={baseFontSize}
              onMerged={() => {
                db.fetchRecords();
                // Auto-advance
                const curIdx = (db as any).records?.findIndex?.((r: any) => numId(r.id) === db.selectedId) ?? -1;
                const next = (db as any).records?.[curIdx + 1] || (db as any).records?.[curIdx - 1];
                if (next) db.setSelectedId(numId(next.id));
              }}
              onDeleted={() => {
                db.fetchRecords();
                const curIdx = (db as any).records?.findIndex?.((r: any) => numId(r.id) === db.selectedId) ?? -1;
                const next = (db as any).records?.[curIdx + 1] || (db as any).records?.[curIdx - 1];
                if (next) db.setSelectedId(numId(next.id));
              }}
            />

            {/* Touch bar + spawn links moved to top of detail body */}
          </div>
        </div>
          );
        })()}
      </div>

      {/* Related dialog */}
      <RelatedDialog
        open={showRelatedDialog !== null}
        model={db.selectedModel}
        selectedRecord={showRelatedDialog === 'detail' ? db.selectedRecord : null}
        selectedRowIds={db.selectedRowIds}
        fontSize={baseFontSize}
        onClose={() => setShowRelatedDialog(null)}
      />

      {/* Reports dialog */}
      <ReportsDialog
        open={showReportsDialog !== null}
        model={showReportsDialog === 'detail' ? shownModel : db.selectedModel}
        context={showReportsDialog || 'list'}
        selectedId={showReportsDialog === 'detail' ? shownId : pickedOne(db)}
        theme={t}
        fontSize={baseFontSize}
        onClose={() => setShowReportsDialog(null)}
        listRecords={db.displayRecords}
        readList={() => readPrintedList(db)}
        companyInfo={companyInfo}
        onExecuteReport={(report) => {
          const config = report.config as any || {};
          const own = ['open_dedup_panel', 'normalize_phones', 'email_quality_scan', EMAIL_DOCUMENTS, ADJUSTMENT_LIST, 'markdown_template'].includes(config.action)
            || (report.output_type || '').toLowerCase() === 'merge';
          if (own) void runListAction(report);
          return own;
        }}
      />

      {/* Reassign Project dialog */}
      {showReassignDialog && (
        <ReassignProjectDialog
          selectedIds={Array.from(db.selectedRowIds)}
          model={db.selectedModel}
          onClose={() => setShowReassignDialog(false)}
          onDone={() => { setShowReassignDialog(false); db.fetchRecords(); }}
        />
      )}

      {/* Markdown template editor — opened from Reports (merge/template type) */}
      {showMarkdownTemplate && (
        <div
          data-wc="md-template-backdrop"
          className="db-md-overlay"
          onClick={(e) => { if (e.target === e.currentTarget) setShowMarkdownTemplate(null); }}
        >
          <div className="db-md-dialog">
            <div className="db-md-header">
              <span className="db-md-title">
                {mdTemplateName || 'Markdown Template'}
                <span className="db-md-subtitle" style={{ fontSize: baseFontSize - 1 }}>
                  {showMarkdownTemplate === 'list'
                    ? `${mdTemplateRows.length} records`
                    : shownId ? `Record #${shownId}` : ''}
                </span>
              </span>
              <button onClick={() => setShowMarkdownTemplate(null)} className="db-md-close">&times;</button>
            </div>
            <div className="db-md-body">
              <MarkdownEditor
                value={mdTemplateContent}
                onChange={setMdTemplateContent}
                record={showMarkdownTemplate === 'detail' ? mdTemplateRecord ?? undefined : undefined}
                listData={showMarkdownTemplate === 'list' ? mdTemplateRows : undefined}
                modelName={db.selectedModel}
                fieldPaths={db.allFields.map((f): FieldPath => ({ path: f, label: f }))}
                templateName={mdTemplateName}
                height={500}
              />
            </div>
          </div>
        </div>
      )}

      {/* Field order dialog — unified for list and detail, applies separately */}
      <FieldOrderDialog
        open={showLayoutDialog !== null}
        mode={showLayoutDialog || 'list'}
        allFields={db.allFields}
        modelName={db.selectedModel || undefined}
        onCalculatedChange={() => db.fetchRecords()}
        visibleFields={showLayoutDialog === 'detail' ? db.visibleDetailFields : db.visibleListFields}
        fieldBehaviors={db.fieldBehaviors}
        rowSizes={db.detailRowSizes}
        colWidths={{ ...db.specWidths, ...db.colWidths }}
        savedLayouts={db.savedViews.map((v) => ({ ...v, list: toFieldNames(v.list), detail: toFieldNames(v.detail) }))}
        activeLayoutName={db.activeViewName}
        theme={theme}
        sampleRecord={db.records?.[0]}
        onApply={(fields, rowSizes, colWidths) => {
          if (showLayoutDialog === 'detail') {
            db.updateDetailLayout(fields, rowSizes);
          } else {
            db.updateListLayout(fields, colWidths);
            db.setColWidths(prev => ({ ...prev, ...colWidths }));
          }
        }}
        onSaveLayout={(name, fields, widths) => {
          if (widths) db.setColWidths(prev => ({ ...prev, ...widths }));
          db.saveView(name, fields, showLayoutDialog || 'list', widths);
        }}
        onLoadLayout={(layout) => db.loadView(layout)}
        onDeleteLayout={(name) => db.deleteView(name)}
        onClose={() => setShowLayoutDialog(null)}
        pairedViewName={pairedViewName}
        onPairedViewChange={setPairedViewName}
        relatedModels={db.relatedModels}
        onRelatedModelsChange={db.setRelatedModels}
      />
    </div>
    {imagePopup}
    </>
  );
};

// ---------------------------------------------------------------------------
// ReassignProjectDialog — batch reassign selected records to a different project
// ---------------------------------------------------------------------------

function ReassignProjectDialog({
  selectedIds,
  model,
  onClose,
  onDone,
}: {
  selectedIds: number[];
  model: string;
  onClose: () => void;
  onDone: () => void;
}) {
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<any[]>([]);
  const [searching, setSearching] = useState(false);
  const [selectedProject, setSelectedProject] = useState<any>(null);
  const [weeksShift, setWeeksShift] = useState(0);
  const [applying, setApplying] = useState(false);
  const [result, setResult] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => { inputRef.current?.focus(); }, []);

  const doSearch = useCallback(async (q: string) => {
    if (q.length < 2) { setResults([]); return; }
    setSearching(true);
    try {
      const { getRecords } = await import('@/api/wcapi');
      const res = await getRecords('project', { keyword: q, limit: 15 }) as any;
      setResults(res?.results || []);
    } catch { setResults([]); }
    setSearching(false);
  }, []);

  const handleInput = (val: string) => {
    setQuery(val);
    setSelectedProject(null);
    if (debounceRef.current) clearTimeout(debounceRef.current);
    debounceRef.current = setTimeout(() => doSearch(val), 300);
  };

  const handleApply = async () => {
    if (!selectedProject) return;
    setApplying(true);
    try {
      const { manageAction, saveRecord: sr } = await import('@/api/wcapi');

      // Reassign project
      await manageAction('reassign_project', {
        action_ids: selectedIds,
        project_id: selectedProject.id,
        project_name: selectedProject.name || selectedProject.ida,
      });

      // Shift dates if requested
      if (weeksShift > 0) {
        const shiftMs = weeksShift * 7 * 24 * 60 * 60 * 1000;
        for (const id of selectedIds) {
          try {
            const { getRecord } = await import('@/api/wcapi');
            const rec = await getRecord(model, id) as any;
            const data = rec?.record ?? rec;
            const updates: Record<string, any> = { id };
            if (data?.dt_start) updates.dt_start = data.dt_start + shiftMs;
            if (data?.dt_deadline) updates.dt_deadline = data.dt_deadline + shiftMs;
            if (Object.keys(updates).length > 1) await sr(model, updates);
          } catch (e) { console.error(`Failed to shift dates for ${id}:`, e); }
        }
      }

      setResult(`Reassigned ${selectedIds.length} records to "${selectedProject.name}"${weeksShift > 0 ? ` and shifted dates +${weeksShift} weeks` : ''}`);
      setTimeout(onDone, 1500);
    } catch (e: any) {
      setResult(`Error: ${e?.message || 'failed'}`);
      setApplying(false);
    }
  };

  return (
    <div
      className="db-md-overlay"
      onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}
    >
      <div className="db-md-dialog" style={{ maxWidth: 480, minHeight: 'auto' }}>
        <div className="db-md-header">
          <span className="db-md-title">Reassign {selectedIds.length} records to project</span>
          <button onClick={onClose} className="db-md-close">&times;</button>
        </div>
        <div style={{ padding: '12px 16px', display: 'flex', flexDirection: 'column', gap: 10 }}>
          {/* Project search */}
          <div>
            <label className="db-text-dim" style={{ fontSize: 11, display: 'block', marginBottom: 4 }}>project</label>
            <input
              ref={inputRef}
              type="text"
              value={selectedProject ? selectedProject.name : query}
              onChange={(e) => handleInput(e.target.value)}
              onFocus={() => { if (selectedProject) { setSelectedProject(null); setQuery(''); } }}
              placeholder="Search project..."
              className="db-input"
              style={{ width: '100%', fontSize: 13, padding: '6px 10px' }}
            />
            {searching && <div style={{ fontSize: 10, color: 'var(--db-text-muted)', padding: '4px 0' }}>Searching...</div>}
            {results.length > 0 && !selectedProject && (
              <div style={{ maxHeight: 200, overflowY: 'auto', marginTop: 4, border: '1px solid var(--db-border)', borderRadius: 4 }}>
                {results.map((r) => (
                  <button
                    key={r.id}
                    onClick={() => { setSelectedProject(r); setResults([]); }}
                    className="db-list-row"
                    style={{ display: 'flex', gap: 8, padding: '6px 10px', width: '100%', textAlign: 'left', fontSize: 12, cursor: 'pointer' }}
                  >
                    <span className="font-mono" style={{ width: 60, flexShrink: 0, color: 'var(--db-text-dim)' }}>
                      {r.ida || `#${r.id}`}
                    </span>
                    <span className="truncate" style={{ flex: 1 }}>{r.name || r.intent || ''}</span>
                    <span style={{ fontSize: 10, color: 'var(--db-text-muted)' }}><ValueLabel model="project" field="status" value={r.status} /></span>
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* Date shift */}
          <div>
            <label className="db-text-dim" style={{ fontSize: 11, display: 'block', marginBottom: 4 }}>shift dates forward</label>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <input
                type="number"
                min={0}
                max={52}
                value={weeksShift}
                onChange={(e) => setWeeksShift(Math.max(0, parseInt(e.target.value) || 0))}
                className="db-input"
                style={{ width: 60, fontSize: 13, padding: '6px 10px', textAlign: 'right' }}
              />
              <span className="db-text-muted" style={{ fontSize: 12 }}>weeks</span>
            </div>
          </div>

          {/* Result / Apply */}
          {result && (
            <div style={{ fontSize: 12, color: result.startsWith('Error') ? 'var(--db-text-error, #ef4444)' : 'var(--db-text-success, #22c55e)', padding: '4px 0' }}>
              {result}
            </div>
          )}
          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, paddingTop: 4 }}>
            <button onClick={onClose} className="db-text-dim" style={{ fontSize: 12, padding: '6px 12px' }}>Cancel</button>
            <button
              onClick={handleApply}
              disabled={!selectedProject || applying}
              className="rounded px-3 py-1.5 text-sm font-medium"
              style={{
                background: selectedProject && !applying ? 'var(--db-accent, #3b82f6)' : 'var(--db-surface-alt)',
                color: selectedProject && !applying ? '#fff' : 'var(--db-text-dim)',
                cursor: selectedProject && !applying ? 'pointer' : 'default',
              }}
            >
              {applying ? 'Applying...' : `Reassign${weeksShift > 0 ? ` + shift ${weeksShift}w` : ''}`}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

export default DataBrowser;
