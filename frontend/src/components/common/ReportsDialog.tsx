/**
 * ReportsDialog — Reports selector.
 *
 * WC2 behavior:
 *   - Cmd+P           → print primary report (sort_order 0, no dialog)
 *   - Print button / Cmd+Opt+P → open this dialog
 *   - Double-click row → execute that report
 *   - Report Setup     → open report for editing (authority-gated)
 *   - New Report       → create a new report (authority-gated)
 *
 * Data source: getRecords('report', { target_model }) filtered client-side
 *
 * LastChecked: 2026-07-21 | WhereUsed: DataBrowser, TransactionDetailBase | WhoCreated: Bill+Claude
 */
import React, { useEffect, useState, useCallback, useRef } from 'react';
import { useDispatch } from 'react-redux';
import { showToast } from '@/store/slices/toastSlice';
import apiClient from '@/api/axios';
import { getRecords, getRecord, saveRecord, createRecord, getFormLibrary, checkoutForm, submitFormToLibrary, restoreFormFromLibrary } from '@/api/wcapi';
import { actsOnSelection } from '@/pages/admin/reportOnSelection';
import type { FormLibraryEntry } from '@/api/wcapi';
import type { PrintedList } from '@/pages/admin/printedList';
import { openUniversalPrint } from '@/components/print/UniversalPrint';
import { safeHref } from '@/utils/safeHref';
import { useWindowInFront } from '@/context/WindowInFrontContext';
import { refusalMessage } from '@/hooks/useRecordForm';
import { fetchPrintLayout } from '@/hooks/usePrintLayout'; // fallback for reports without config.form
import PrintLayoutDesigner from '@/components/print/PrintLayoutDesigner';
import type { PrintLayout } from '@/components/print/printLayoutTypes';
import TokenBuilder from './TokenBuilder';
import './ReportsDialog.css';
// ParadeOfReports available at /parade route — launched as a Report record, not a dialog button

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface ReportRecord {
  id: number;
  name: string;
  target_model?: string;
  category?: string;
  output_type?: string;
  description?: string;
  sort_order?: number;
  report_type?: 'list' | 'record' | string;
  format?: string;
  config?: Record<string, unknown>;
}

interface Props {
  open: boolean;
  model: string;
  context: 'list' | 'detail';
  /** Selected record ID for detail-context reports */
  selectedId: number | null;
  /** The records on screen: a sample for the layout designer */
  listRecords?: any[];
  theme: {
    bg: string; surface: string; surfaceAlt: string;
    border: string; borderLight: string;
    text: string; textMuted: string; textDim: string;
    accent: string; accentGreen: string; accentGold: string; accentRed: string; accentPurple: string;
    [k: string]: string;
  };
  fontSize: number;
  onClose: () => void;
  /** Called when user double-clicks a report row — executes the report.
   *  Returns true when the page ran it; any other report runs here. */
  onExecuteReport?: (report: ReportRecord) => boolean;
  /** Reads what a list report prints: every record the list covers, not the page in listRecords. */
  readList?: () => Promise<PrintedList>;
  /** Company info for print headers/footers */
  companyInfo?: any;
  /** Whether user has edit authority on reports (default true) */
  canEditReports?: boolean;
  /** Whether user has create authority on reports (default true) */
  canCreateReports?: boolean;
}

/** A screen Report that holds a form's rows and names no screen. */
const isFormLayout = (r: ReportRecord) =>
  r.output_type === 'screen' && Array.isArray(r.config?.rows) && !r.config?.screen_url;

// ---------------------------------------------------------------------------
// Output type display
// ---------------------------------------------------------------------------

const OUTPUT_TYPE_LABELS: Record<string, { label: string; icon: string }> = {
  print:  { label: 'Print',  icon: '🖨️' },
  email:  { label: 'Email',  icon: '✉️' },
  export: { label: 'Export', icon: '📤' },
  label:  { label: 'Label',  icon: '🏷️' },
  letter: { label: 'Letter', icon: '📝' },
  list:   { label: 'List',   icon: '📋' },
  api:    { label: 'API',    icon: '🔗' },
  json:   { label: 'JSON',   icon: '{ }' },
  merge:  { label: 'Template', icon: '📝' },
  screen: { label: 'Screen', icon: '🖥️' },
};

// ---------------------------------------------------------------------------
// Category badge colors
// ---------------------------------------------------------------------------

const CATEGORY_COLORS: Record<string, string> = {
  report:     '#0e639c',
  financial:  '#0e639c',
  statement:  '#1a6b2e',
  inventory:  '#1a6b2e',
  list:       '#6f42c1',
  operational:'#6f42c1',
  summary:    '#fd7e14',
  customer:   '#fd7e14',
  letter:     '#2c8c99',
  label:      '#9c6b0e',
  export:     '#666',
  utility:    '#555',
  default:    '#555',
};

function categoryColor(cat?: string): string {
  if (!cat) return CATEGORY_COLORS.default;
  return CATEGORY_COLORS[cat.toLowerCase()] || CATEGORY_COLORS.default;
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const ReportsDialog: React.FC<Props> = ({
  open, model, context, selectedId, listRecords, readList,
  fontSize, onClose,
  onExecuteReport,
  companyInfo,
  canEditReports = true,
  canCreateReports = true,
}) => {
  const dispatch = useDispatch();
  const inFront = useWindowInFront();
  const [reports, setReports] = useState<ReportRecord[]>([]);
  const [loading, setLoading] = useState(false);
  const [loadedModel, setLoadedModel] = useState('');
  const [selectedIndex, setSelectedIndex] = useState<number>(-1);
  const listRef = useRef<HTMLDivElement>(null);

  // --- DesignMode ---
  const [designMode, setDesignMode] = useState(false);
  const [tokenMode, setTokenMode] = useState(false);
  const [designReport, setDesignReport] = useState<ReportRecord | null>(null);
  const [designLayout, setDesignLayout] = useState<PrintLayout | null>(null);
  const [designSampleData, setDesignSampleData] = useState<any>(null);


  // --- Library ---
  const [libraryOpen, setLibraryOpen] = useState(false);
  const [libraryForms, setLibraryForms] = useState<FormLibraryEntry[]>([]);
  const [libraryLoading, setLibraryLoading] = useState(false);
  const [libraryStatus, setLibraryStatus] = useState('');

  const openLibrary = useCallback(() => {
    setLibraryOpen(true);
    setLibraryLoading(true);
    setLibraryStatus('');
    getFormLibrary(model).then(result => {
      setLibraryForms(result.forms);
      setLibraryStatus(result.forms.length === 0 ? `No forms in library for ${model}` : '');
    }).catch(err => {
      setLibraryStatus(`Library unavailable: ${err?.message || 'connection error'}`);
      setLibraryForms([]);
    }).finally(() => setLibraryLoading(false));
  }, [model]);

  const handleCheckout = useCallback(async (entry: FormLibraryEntry) => {
    setLibraryStatus('Checking out...');
    try {
      // Fetch the full report record from the library
      const fullRecord = await getRecord('report', entry.id);
      const record = (fullRecord as any)?.record || fullRecord;
      const result = await checkoutForm(entry.uuid, record);
      setLibraryStatus(`${result.action === 'created' ? 'Checked out' : 'Updated'}: ${entry.name}`);
      // Refresh the report list
      setLoadedModel('');
      setTimeout(() => setLibraryOpen(false), 1200);
    } catch (err: any) {
      setLibraryStatus(`Checkout failed: ${err?.message || 'error'}`);
    }
  }, []);

  const handleSubmitToLibrary = useCallback(async (report: ReportRecord) => {
    try {
      const result = await submitFormToLibrary(report.id);
      setLibraryStatus(`Submitted: ${result.name}`);
    } catch (err: any) {
      setLibraryStatus(`Submit failed: ${err?.message || 'error'}`);
    }
  }, []);

  const handleRestore = useCallback(async (report: ReportRecord) => {
    try {
      await restoreFormFromLibrary(report.id);
      setLoadedModel(''); // refresh
      setLibraryStatus(`Restored: ${report.name} to library original`);
    } catch (err: any) {
      setLibraryStatus(`Restore failed: ${err?.message || 'error'}`);
    }
  }, []);

  const enterDesignMode = useCallback(async (report: ReportRecord) => {
    // Load layout from report.config.form or fallback to Setting
    let layout: PrintLayout;
    const form = report.config?.form as PrintLayout | undefined;
    if (form?.sections) {
      layout = form;
    } else {
      layout = await fetchPrintLayout(model);
    }
    // Load sample data
    let sample: any = null;
    if (selectedId) {
      try {
        const res = await getRecord(model, selectedId);
        sample = (res as any)?.record || res;
      } catch { /* proceed without sample */ }
    } else if (listRecords?.length) {
      sample = context === 'list' ? { rows: listRecords.slice(0, 10) } : listRecords[0];
    }
    setDesignReport(report);
    setDesignLayout(layout);
    setDesignSampleData(sample);
    setDesignMode(true);
  }, [model, selectedId, listRecords, context]);

  const handleDesignSave = useCallback(async (layout: PrintLayout) => {
    if (!designReport) return;
    await saveRecord('report', {
      id: designReport.id,
      config: { ...(designReport.config || {}), form: layout },
    });
    // Refresh report list
    setLoadedModel('');
    setDesignMode(false);
    setDesignReport(null);
    setDesignLayout(null);
  }, [designReport]);

  const exitDesignMode = useCallback(() => {
    setDesignMode(false);
    setDesignReport(null);
    setDesignLayout(null);
    setDesignSampleData(null);
  }, []);

  // ---- Fetch reports for this model ----
  useEffect(() => {
    if (!open || !model || loadedModel === model) return;
    setLoading(true);
    getRecords('report', { target_model: model }).then((result: any) => {
      const rows: ReportRecord[] = result?.results || result?.records || result?.data?.results || result?.data?.records || [];
      // Sort: sort_order asc, then name
      rows.sort((a, b) => {
        const sa = a.sort_order ?? 999;
        const sb = b.sort_order ?? 999;
        if (sa !== sb) return sa - sb;
        return (a.name || '').localeCompare(b.name || '');
      });
      setReports(rows);
      setLoadedModel(model);
      setSelectedIndex(rows.length > 0 ? 0 : -1);
    }).catch((err: any) => {
      setReports([]);
      setLoadedModel(model);
      dispatch(showToast({ message: `The ${model} reports could not be read: ${err?.response?.data?.message || err?.message || err}`, type: 'error' }));
    }).finally(() => setLoading(false));
  }, [open, model, loadedModel, dispatch]);

  // Reset when model changes
  useEffect(() => { setLoadedModel(''); }, [model]);

  // ---- Filter by context ----
  // All reports show in both contexts — reports apply to the model, not to a specific view.
  // The context only affects execution (list = all selected, detail = one record).
  // Export reports are hidden until the export command exists (Bill, 2026-09-26): /wcapi/export/
  // was never a route, and the fallback below would run them as print reports.
  // An export that acts on the selected records by an action of its own (Inventory Adjustment List, Q847) does
  // exist and is offered: hidden with the rest, it could not be run where several items are chosen.
  // A record form's layout (Invoice Form, Order Form, ...) is no report and has no screen to open: the form is the
  // record's own page. The record stays, for the forms and cards that read their layout from it.
  const filteredReports = reports.filter((r) => ((r.output_type || '').toLowerCase() !== 'export'
    || actsOnSelection(r.config?.action)) && !isFormLayout(r));

  // Scroll selected row into view
  useEffect(() => {
    if (selectedIndex < 0 || !listRef.current) return;
    const rows = listRef.current.querySelectorAll('[data-wc="reports-dialog-row"]');
    rows[selectedIndex]?.scrollIntoView({ block: 'nearest' });
  }, [selectedIndex]);

  // ---- Execute report (double-click or Enter) ----
  const executeReport = useCallback(async (report: ReportRecord) => {
    if (onExecuteReport?.(report)) {
      onClose();
      return;
    }
    const say = (message: string, type: 'error' | 'info') => dispatch(showToast({ message, type }));
    const ot = (report.output_type || '').toLowerCase();

    // Print reports → universal print renderer (JSON-driven). One with a server template and no
    // form is the server's to draw, below.
    const form = report.config?.form as PrintLayout | undefined;
    if (ot === 'print' && (form || !report.config?.template)) {
      onClose();
      try {
        const layout = form || await fetchPrintLayout(model);
        const has = (type: string) => layout.sections.some((s) => s.type === type);
        const printOpts = { reportConfig: report.config || {}, report: { id: report.id, name: report.name } };

        if (has('data_table') && !has('address_blocks')) {       // a list: one row a record
          if (!readList) { say(`${report.name} prints a list: run it from one`, 'info'); return; }
          await openUniversalPrint(readList, companyInfo, layout, printOpts);
        } else if (selectedId) {                                 // one record's document
          const recordRes = await getRecord(model, selectedId);
          await openUniversalPrint((recordRes as any)?.record || recordRes, companyInfo, layout, printOpts);
        } else {
          say(`${report.name} prints one ${model}: select one in the list first`, 'info');
        }
      } catch (e: any) {
        say(`${report.name} did not print: ${e?.response?.data?.message || e?.message || e}`, 'error');
      }
      return;
    }

    // Screen reports → navigate to config.screen_url (e.g. /parade)
    if (ot === 'screen') {
      const screenUrl = (report.config as any)?.screen_url;
      const url = safeHref(screenUrl);
      if (url) {
        window.open(url, '_blank');
      } else if (screenUrl) {
        say(`${report.name} names an address that is not a web page: ${screenUrl}`, 'error');
      } else {
        say(`${report.name} has no screen to open`, 'info');
      }
      onClose();
      return;
    }

    if (ot === 'json' || ot === 'search') {
      say(`${report.name} does not run from the Reports dialog`, 'info');
      onClose();
      return;
    }

    // Fallback — open report endpoint in new tab
    const reportName = encodeURIComponent(report.name);
    const modelName = encodeURIComponent(model);
    let url = `/wcapi/report/run/?report=${reportName}&model=${modelName}`;
    if (selectedId) {
      url += `&id=${selectedId}`;
    }
    // Fetched by the application with the sign-in token, then shown: a new tab's own request
    // carries no token, and no browser session signs anyone in (Bill, 2026-12-25, Q563).
    const tab = window.open('about:blank', '_blank');
    try {
      const res = await apiClient.get(url, { responseType: 'blob' });
      const blobUrl = URL.createObjectURL(res.data as Blob);
      if (tab) tab.location.href = blobUrl; else window.open(blobUrl, '_blank');
      setTimeout(() => URL.revokeObjectURL(blobUrl), 60_000);
    } catch (e: any) {
      tab?.close();
      // The page was asked for as a blob, so a refusal comes back as one: its JSON is read, then it is said as
      // every refusal is. An answer that is no JSON leaves what the request itself said.
      const body = e?.response?.data;
      if (body instanceof Blob) {
        try { e.response.data = JSON.parse(await body.text()); } catch { e.response.data = undefined; }
      }
      say(`${report.name} did not open: ${refusalMessage(e)}`, 'error');
    }
    onClose();
  }, [onExecuteReport, model, selectedId, readList, companyInfo, dispatch, onClose]);

  // ---- Keyboard: Escape, Enter, Arrow keys ----
  useEffect(() => {
    if (!open || !inFront) return;              // Enter in the window in front must not run a report left open behind it
    const handler = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { onClose(); return; }
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        setSelectedIndex(prev => Math.min(prev + 1, filteredReports.length - 1));
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        setSelectedIndex(prev => Math.max(prev - 1, 0));
      } else if (e.key === 'Enter' && selectedIndex >= 0 && selectedIndex < filteredReports.length) {
        e.preventDefault();
        executeReport(filteredReports[selectedIndex]);
      }
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, [open, inFront, onClose, selectedIndex, filteredReports.length, executeReport]);

  if (!open) return null;

  const isPrimary = (r: ReportRecord) => (r.sort_order ?? 999) === 0;

  // Set font-size custom properties on the root element
  const rootStyle = {
    '--rd-fs': `${fontSize}px`,
    '--rd-fs-sm': `${fontSize - 1}px`,
    '--rd-fs-xs': `${fontSize - 2}px`,
    '--rd-fs-xxs': `${fontSize - 3}px`,
    '--rd-fs-xxxs': `${fontSize - 4}px`,
    '--rd-fs-lg': `${fontSize + 2}px`,
  } as React.CSSProperties;

  return (
    // Backdrop
    <div data-wc="reports-dialog-backdrop"
      className="rd-backdrop"
      onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}
      style={rootStyle}>

      {/* Full-screen editor overlay — separate from ReportsDialog */}
      {designMode && (
        <div data-wc="reports-editor-overlay" className="rd-editor-overlay">
          <div className="rd-editor-container">
            {designMode && designReport && designLayout && (
              <PrintLayoutDesigner
                report={designReport}
                model={model}
                layout={designLayout}
                fontSize={fontSize}
                companyInfo={companyInfo}
                sampleData={designSampleData}
                onSave={handleDesignSave}
                onClose={exitDesignMode}
              />
            )}
          </div>
        </div>
      )}

      {/* Reports list dialog */}
      <div data-wc="reports-dialog" className="rd-dialog" role="dialog" aria-modal="true" aria-label="Reports">

        {/* Header */}
        <div className="rd-header">
          <div>
            <span className="rd-header-title">Reports</span>
            <span className="rd-header-model">{model}</span>
          </div>
          <button onClick={onClose} className="rd-close-btn">&times;</button>
        </div>

        {/* Column headers */}
        <div className="rd-col-headers">
          <span>Type</span>
          <span>Report Name</span>
          <span className="rd-col-header--center">Output</span>
        </div>

        {/* Body — report list OR token builder */}
        <div className="rd-body">

        {tokenMode ? (
          <div style={{ flex: 1, overflow: 'hidden' }}>
            <TokenBuilder model={model} onClose={() => setTokenMode(false)} />
          </div>
        ) : (
        <div ref={listRef} className="rd-list">
          {/* {{}} Tokens row — always first */}
          <div
            data-wc="reports-dialog-tokens"
            className="rd-row"
            onClick={() => setTokenMode(true)}
            style={{ cursor: 'pointer' }}
          >
            <span className="rd-category-badge" style={{ background: '#0e7490' }}>tokens</span>
            <div className="rd-name-cell">
              <div className="rd-name-row">
                <span className="rd-name-text">{'{{'} Tokens {'}}'}</span>
              </div>
              <div className="rd-description">Copy field tokens to paste into Gmail, Word, Pages</div>
            </div>
            <span className="rd-output-cell">
              <span className="rd-output-label">
                <span>📋</span>
                <span>Clipboard</span>
              </span>
            </span>
          </div>

          {loading && (
            <div className="rd-loading">Loading...</div>
          )}
          {!loading && filteredReports.length === 0 && (
            <div className="rd-empty">No {model} reports your role may run</div>
          )}
          {!loading && filteredReports.map((report, i) => {
            const isSelected = i === selectedIndex;
            const primary = isPrimary(report);
            const hasForm = !!(report.config as any)?.form;
            const editorTag = hasForm ? 'layout' : null;
            const ot = OUTPUT_TYPE_LABELS[report.output_type || 'print'] || OUTPUT_TYPE_LABELS.print;

            const rowClasses = [
              'rd-row',
              isSelected && 'rd-row--selected',
              primary && 'rd-row--primary',
            ].filter(Boolean).join(' ');

            return (
              <div key={report.id}
                data-wc="reports-dialog-row"
                className={rowClasses}
                onClick={(e) => {
                  if (e.shiftKey && canEditReports) { enterDesignMode(report); return; }
                  setSelectedIndex(i);
                }}
                onDoubleClick={() => executeReport(report)}
              >
                {/* Category badge */}
                <span className="rd-category-badge"
                  style={{ background: categoryColor(report.category) }}
                >{report.category || 'report'}</span>

                {/* Name + description */}
                <div className="rd-name-cell">
                  <div className="rd-name-row">
                    <span className="rd-name-text">{report.name}</span>
                    {primary && (
                      <span className="rd-primary-tag">PRIMARY</span>
                    )}
                  </div>
                  {report.description && (
                    <div className="rd-description">{report.description}</div>
                  )}
                </div>

                {/* Output type */}
                <span className="rd-output-cell">
                  <span className="rd-output-label">
                    <span>{ot.icon}</span>
                    <span>{ot.label}</span>
                  </span>
                  {editorTag && (
                    <span className="rd-editor-tag">{editorTag}</span>
                  )}
                </span>

              </div>
            );
          })}
        </div>

        )}{/* end tokenMode ternary */}

        {/* Library pane — shows available forms from Andi/Alice */}
        {libraryOpen && (
          <div className="rd-library-pane">
            <div className="rd-library-header">
              <span>Form Library — {model}</span>
              <span className="rd-library-header-hint">Double-click to check out</span>
            </div>
            <div className="rd-library-list">
              {libraryLoading && (
                <div className="rd-loading">Loading library...</div>
              )}
              {!libraryLoading && libraryForms.length === 0 && (
                <div className="rd-empty">
                  {libraryStatus || `No forms available for ${model}`}
                </div>
              )}
              {!libraryLoading && libraryForms.map((entry) => (
                <div key={entry.uuid}
                  className="rd-library-row"
                  onDoubleClick={() => handleCheckout(entry)}
                >
                  <div>
                    <div className="rd-library-name">{entry.name}</div>
                    {entry.description && (
                      <div className="rd-library-desc">{entry.description}</div>
                    )}
                  </div>
                  <span className="rd-library-stat">{entry.row_count} rows</span>
                  <span className="rd-library-stat">{entry.field_count} fields</span>
                </div>
              ))}
            </div>
          </div>
        )}


        </div>{/* end body flex row */}

        {/* Footer — Library select, Edit button, New Report select */}
        <div className="rd-footer">
          <div className="rd-footer-info">
            {context === 'detail' && selectedId ? `Record #${selectedId}` : 'List reports'}
            {' · Double-click to print · '}
            <span className="rd-footer-shortcut">
              {navigator.platform.includes('Mac') ? '⌘P' : 'Ctrl+P'} = Primary
            </span>
            {libraryStatus && (
              <span className="rd-footer-status">{libraryStatus}</span>
            )}
          </div>
          <div className="rd-footer-actions">
            {/* Library select */}
            <select
              data-wc="reports-library-select"
              className="rd-select"
              value=""
              onChange={(e) => {
                const action = e.target.value;
                e.target.value = '';
                if (action === 'browse') openLibrary();
                else if (action === 'submit' && selectedIndex >= 0 && selectedIndex < filteredReports.length) {
                  handleSubmitToLibrary(filteredReports[selectedIndex]);
                }
                else if (action === 'restore' && selectedIndex >= 0 && selectedIndex < filteredReports.length) {
                  handleRestore(filteredReports[selectedIndex]);
                }
              }}
            >
              <option value="" disabled>Library</option>
              <option value="browse">Browse</option>
              {selectedIndex >= 0 && selectedIndex < filteredReports.length && (
                <option value="submit">Submit</option>
              )}
              {selectedIndex >= 0 && selectedIndex < filteredReports.length &&
                (filteredReports[selectedIndex]?.config as any)?.library_original && (
                <option value="restore">Restore</option>
              )}
            </select>

            {/* Edit — smart button, routes to correct editor */}
            {canEditReports && selectedIndex >= 0 && selectedIndex < filteredReports.length && (
              <button
                data-wc="reports-edit-button"
                className="rd-edit-btn"
                onClick={() => enterDesignMode(filteredReports[selectedIndex])}
                title="Edit report layout"
              >
                Edit
              </button>
            )}

            {/* New Report select */}
            {canCreateReports && (
              <select
                data-wc="reports-new-select"
                className="rd-new-report-select"
                value=""
                onChange={(e) => {
                  const outputType = e.target.value;
                  e.target.value = '';
                  if (!outputType) return;
                  createRecord('report', {
                    name: `New ${outputType.charAt(0).toUpperCase() + outputType.slice(1)} Report`,
                    target_model: model,
                    output_type: outputType,
                  }).then((res: any) => {
                    const newId = res?.id ?? res?.record?.id;
                    setLoadedModel(''); // refresh list
                    if (newId) {
                      window.open(`/report?search=${newId}`, '_blank');
                    }
                  });
                }}
              >
                <option value="" disabled className="rd-new-report-option">New Report</option>
                <option value="print" className="rd-new-report-option">Print</option>
                <option value="email" className="rd-new-report-option">Email</option>
                <option value="label" className="rd-new-report-option">Label</option>
                <option value="screen" className="rd-new-report-option">Screen</option>
                <option value="api" className="rd-new-report-option">API</option>
              </select>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};

export default ReportsDialog;
export type { Props as ReportsDialogProps };
