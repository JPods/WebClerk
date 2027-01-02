/**
 * AliceDashboard — Alice's coaching and monitoring dashboard.
 *
 * Shows: coaching tips, console errors, user actions, training docs,
 * system health, and "Ask Alice" input.
 *
 * Route: /alice-dashboard
 */
import React, { useCallback, useEffect, useMemo, useState, Suspense } from 'react';
import { getRecord, getRecords, mayEditRecord, saveRecord, createRecord } from '@/api/wcapi';
import { everyRecord } from '@/api/everyRecord';
import { createAliceNote } from '@/apps/support/services/aiApi';

/** A question for Alice: an Alice to-do (Action) she reviews in her next coaching cycle; the
 *  asker is recorded as the responsible person by the server. */
function askAlice(question: string) {
  return createAliceNote({
    category: 'pending', role: 'question',
    name: `Ask Alice: ${question.slice(0, 200)}`,
    details: { question },
  });
}
import { safeHref } from '@/utils/safeHref';
import { formatDt } from '@/utils/fieldFormatters';
import { consoleCapture, type ConsoleEntry } from '@/utils/consoleCapture';
import { useAppSelector } from '@/store/hooks';
import ValueLabel from '@/components/common/ValueLabel';
import { priorityColor } from '@/apps/utils/shared/priority';
import { useWindowManager } from '@/context/WindowManagerContext';

import { readQuizSets, type QuizSet } from './quizSets';

const AliceQuiz = React.lazy(() => import('./AliceQuiz'));

/** WCHQ base URL — all training content, flowcharts, and shared resources served from here. */
const WCHQ_URL = "https://www.webclerk.com";

/** The published flowcharts, by section: each has its PDF in backend/static/training/flowcharts/.
 *  What the page says of their number is counted from here. */
const FLOWCHARTS = [
  { title: 'Core Commerce Flow', charts: [
    { name: 'Master Commerce Flow', file: 'wc3-master-flow', desc: 'Market → Contact → Quote → Order → Invoice → Cash → GL' },
    { name: 'Big 4 Transactions', file: 'wc3-big4-transactions', desc: 'Quote/Order/Purchase/Invoice line quantities and pending inventory' },
    { name: 'Order to Invoice', file: 'wc3-order-to-invoice', desc: 'Customer → verify → order → production → backorder/invoice' },
    { name: 'Customer-Centered Sales', file: 'wc3-customer-centered-sales', desc: 'Commerce from the customer perspective' },
  ]},
  { title: 'Inventory & Purchasing', charts: [
    { name: 'Inventory Buckets', file: 'wc3-inventory-buckets', desc: 'on_hand, on_so, on_po, on_wo → available' },
    { name: 'Inventory Costing', file: 'wc3-inventory-costing', desc: 'Layer-based: LIFO / FIFO / Weighted Average' },
    { name: 'Inventory Adjustment', file: 'wc3-inventory-adjustment', desc: 'Physical count → variance → adjustment → audit trail' },
    { name: 'PO Receipt Flow', file: 'wc3-po-receipt', desc: 'Purchase → receive → layers → serials → GL' },
    { name: 'Forecast & Purchasing', file: 'wc3-forecast-purchasing', desc: 'Demand signals → forecast → PO → receive' },
    { name: 'Requisition Management', file: 'wc3-requisition-management', desc: 'Internal procurement: request → approve → PO' },
    { name: 'Bill of Materials', file: 'wc3-bom', desc: 'Assembly tree: expand, build, cost rollup, where-used' },
  ]},
  { title: 'Cross-Instance Commerce', charts: [
    { name: 'PO→SO Bundle', file: 'wc3-po-so-bundle', desc: 'Buyer PO → vendor SO; cost→price mapping; bundle UUID tracking; status polling' },
  ]},
  { title: 'Sales & Marketing', charts: [
    { name: 'Sales Management', file: 'wc3-sales-management', desc: 'Pipeline, activity tracking, performance evaluation' },
    { name: 'Lead Qualification', file: 'wc3-lead-qualification', desc: 'Marketing → leads → qualify → commit or disqualify' },
    { name: 'Ad Source Tracking', file: 'wc3-ad-source-tracking', desc: 'Campaign ROI: source → lead → customer → revenue' },
    { name: 'Territory Assignment', file: 'wc3-territory-assignment', desc: 'Auto-assign rep & sales ID by geography' },
    { name: 'Commission Calculation', file: 'wc3-commission-calculation', desc: 'Rep rate × item commissionableness → line commission' },
    { name: 'Price Cascade', file: 'wc3-price-cascade', desc: 'First-match-wins: item → level → customer → final price' },
  ]},
  { title: 'Support & Service', charts: [
    { name: 'Service & RMA', file: 'wc3-service-rma', desc: 'Track, route, resolve, learn (Pareto + Alice)' },
    { name: 'Returns & Credits', file: 'wc3-returns-credits', desc: 'RMA → credit memo → inventory reversal → GL' },
    { name: 'QA Entity', file: 'wc3-qa-entity', desc: 'Quality inspection, surveys, customer feedback' },
    { name: 'Serial Tracking', file: 'wc3-serial-tracking', desc: 'Receive → reserve → ship → return; warranty' },
  ]},
  { title: 'Financial', charts: [
    { name: 'Cash & GL', file: 'wc3-cash-gl', desc: 'Cash → journals → GL; aging; erosion detection' },
    { name: 'Management Dashboard', file: 'wc3-management-dashboard', desc: 'Input efforts → evaluation → business results' },
  ]},
  { title: 'Organization & Infrastructure', charts: [
    { name: 'Project', file: 'wc3-project', desc: 'Project connects transactions; data layer' },
    { name: 'Action', file: 'wc3-action', desc: 'Universal task: Who/What/Why/When' },
    { name: 'Linkage', file: 'wc3-linkage', desc: 'Data package: project inheritance, transaction chain, item families' },
    { name: 'Contact', file: 'wc3-contact', desc: 'Central identity: roles, linkage' },
    { name: 'Sign-in / Register', file: 'wc3-signin-register', desc: 'Authentication + role assignment' },
    { name: 'RBAC & Field Access', file: 'wc3-rbac-field-access', desc: 'Role → Setting → what each user sees and edits' },
    { name: 'Save Pipeline', file: 'wc3-save-pipeline', desc: 'Setting-driven hooks: pre → validate → save → post → async' },
    { name: 'Document Templates', file: 'wc3-document-template', desc: 'Template-driven: role-based fields, scripts, denormalization' },
    { name: 'Report & Document Output', file: 'wc3-report-output', desc: 'PDF / email / API / webhook / sync bundle' },
    { name: 'Data Sync', file: 'wc3-sync', desc: 'Connection model: bundles, field maps, conflict resolution' },
  ]},
];
const FLOWCHART_COUNT = FLOWCHARTS.reduce((n, section) => n + section.charts.length, 0);

/** One Document of this installation; its text is fetched when it is opened. */
function DocSection({ id, title, subtitle }: { id: number; title: string; subtitle?: string }) {
  const [body, setBody] = useState<string | null>(null);
  const [open, setOpen] = useState(false);

  const handleToggle = useCallback(async () => {
    setOpen(!open);
    if (open || body !== null) return;
    try {
      const res = await getRecord('document', id) as any;
      setBody((res?.record || res)?.body || 'This document has no text.');
    } catch (err) {
      setBody(`Not loaded: ${err instanceof Error ? err.message : String(err)}`);
    }
  }, [open, body, id]);

  return (
    <div className="border border-gray-200 dark:border-gray-700 rounded-lg">
      <button onClick={handleToggle}
        className="w-full flex items-center justify-between p-3 text-left hover:bg-gray-50 dark:hover:bg-gray-800 rounded-lg">
        <div>
          <span className="text-sm font-medium text-gray-800 dark:text-gray-200">{title}</span>
          {subtitle && <span className="ml-2 text-xs text-gray-500">{subtitle}</span>}
        </div>
        <span className="text-gray-400 text-xs">{open ? '▼' : '▶'}</span>
      </button>
      {open && (
        <div className="p-4 border-t border-gray-200 dark:border-gray-700 text-xs text-gray-600 dark:text-gray-400">
          <pre className="whitespace-pre-wrap font-sans">{body ?? 'Loading...'}</pre>
        </div>
      )}
    </div>
  );
}

/** The published Documents this installation holds, by name. No document is named in code. */
function HeldDocuments() {
  const [docs, setDocs] = useState<any[] | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    everyRecord('document', { status: 'published', ordering: 'name' })
      .then(setDocs)
      .catch((err) => setError(err instanceof Error ? err.message : String(err)));
  }, []);

  return (
    <div className="space-y-2">
      {error && <p className="text-xs text-red-600">The documents were not loaded: {error}</p>}
      {!error && docs === null && <p className="text-xs text-gray-400">Loading...</p>}
      {docs?.length === 0 && <p className="text-xs text-gray-500">This installation holds no published document.</p>}
      {docs?.map((doc) => <DocSection key={doc.id} id={doc.id} title={doc.name} subtitle={doc.description} />)}
      <p className="text-xs text-gray-500">
        More: <a className="underline" href={`${WCHQ_URL}/readmes/`} target="_blank" rel="noopener noreferrer">the WebClerk readmes ↗</a>
      </p>
    </div>
  );
}

const ACTIONS_SHOWN = 20;

export default function AliceDashboard() {
  const { user } = useAppSelector((s) => s.auth);
  const { ensureWindow } = useWindowManager();
  const [coaching, setCoaching] = useState<any>(null);
  const [actions, setActions] = useState<any[]>([]);
  /** How many there are; `actions` holds the first of them. */
  const [actionTotal, setActionTotal] = useState(0);
  const [trainingDocs, setTrainingDocs] = useState<any[]>([]);
  const [consoleEntries, setConsoleEntries] = useState<ConsoleEntry[]>([]);
  const [consoleSummary, setConsoleSummary] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [askText, setAskText] = useState('');

  // Read ?tab= and ?report= from URL query params
  const urlTab = useMemo(() => {
    const params = new URLSearchParams(window.location.search);
    return params.get('tab') || 'coaching';
  }, []);

  const [chosenTab, setActiveTab] = useState<string>(urlTab);
  const [quizSets, setQuizSets] = useState<QuizSet[]>([]);
  // Internal AI agents: one wc:ai Setting each (ida ai-<agent>); users may add agents.
  const [aiAgents, setAiAgents] = useState<any[]>([]);
  /** The server takes a save of an agent's Setting from this person: only then is LLM Config offered. */
  const [mayEditAgents, setMayEditAgents] = useState(false);
  const [aiIndex, setAiIndex] = useState(0);
  const [newAgent, setNewAgent] = useState('');
  const [llmSaving, setLlmSaving] = useState(false);
  const llmConfig = aiAgents[aiIndex]?.config || null;
  const setLlmConfig = (config: any) =>
    setAiAgents((list) => list.map((a, i) => (i === aiIndex ? { ...a, config } : a)));
  /** Only a person whose log Alice takes is offered to send it. */
  const maySendConsole = consoleCapture.mayReport();

  // The one list of tabs: the Table of Contents and the row of tabs are both drawn from it.
  const tabs: { tab: string; label: string; desc: string; count?: number }[] = [
    { tab: 'coaching', label: 'Coaching Tips', desc: 'Alice coaching tips per model', count: coaching?.length },
    { tab: 'console', label: 'Console', desc: `Browser console capture${maySendConsole ? ' + send to Alice' : ''}`, count: consoleSummary?.errors + consoleSummary?.warns },
    { tab: 'actions', label: 'My Actions', desc: 'Open actions assigned to you', count: actionTotal },
    { tab: 'training', label: 'Flow', desc: `${FLOWCHART_COUNT} flowcharts + training documents`, count: trainingDocs.length },
    { tab: 'health', label: 'System Health', desc: 'Console health, open actions, training progress' },
    ...(mayEditAgents ? [{ tab: 'llm', label: 'LLM Config', desc: 'Each internal agent: model, endpoint, prompt' }] : []),
    ...(quizSets.length ? [{ tab: 'quiz', label: 'Quiz', desc: 'Commerce knowledge quiz from Alice' }] : []),
    { tab: 'data-quality', label: 'Data Quality', desc: '10 tasks — phone, email, dedup, address, OCR' },
    { tab: 'import', label: 'Import Data', desc: 'File → Alice analysis → mapping → Athena → bundle' },
    { tab: 'library', label: 'Library', desc: 'File upload, Celery pipeline, cloud transfer' },
    { tab: 'reference', label: 'Reference', desc: 'Documents this installation holds, how to extend Alice, MCP guide' },
    { tab: 'parades', label: 'Parades', desc: 'Review all layouts: panel, form, detail, list, card' },
  ];
  const activeTab = tabs.some((t) => t.tab === chosenTab) ? chosenTab : 'coaching';     // an address may name a tab not offered

  // Load data
  useEffect(() => {
    (async () => {
      try {
        // Coaching: each model's help, from its definition (wc:model config.help)
        const cRes = await getRecords('setting', { purpose: 'wc:model', config__help__isnull: 'false', limit: 100 }) as any;
        setCoaching((cRes?.results || []).map((m: any) => ({
          id: m.id, parent_model: m.parent_model,
          config: { tips: m.config?.help?.tips || [], field_help: m.config?.help?.fields },
        })));

        // This person's open Actions: they are among the people assigned, and it is neither complete nor canceled.
        if (user?.id) {
          const aRes = await getRecords('action', { assigned_to__contains: JSON.stringify([{ id: Number(user.id) }]),
            exclude__status__in: 'complete,canceled', ordering: 'priority', limit: ACTIONS_SHOWN });
          setActions(aRes?.results || []);
          setActionTotal(aRes?.total || 0);
        }

        // Training documents
        const tRes = await getRecords('document', { target_model: 'system', status: 'published', ordering: 'name', limit: 20 }) as any;
        setTrainingDocs(tRes?.results || []);

        // Internal AI agents
        const aRes2 = await getRecords('setting', { purpose: 'wc:ai', ordering: 'ida' }) as any;
        setAiAgents(aRes2?.results || []);
        const asked = aRes2?.results?.[0]?.id ?? cRes?.results?.[0]?.id;
        setMayEditAgents(asked ? await mayEditRecord('setting', asked) : false);
      } catch { /* silent */ }
      finally { setLoading(false); }
    })();
  }, []);

  // The Quiz tab is offered when there are questions
  useEffect(() => {
    readQuizSets().then(setQuizSets).catch((err) => console.error('[AliceQuiz] Failed to load quiz sets:', err));
  }, []);

  // Refresh console entries periodically
  useEffect(() => {
    const refresh = () => {
      setConsoleEntries(consoleCapture.getEntries());
      setConsoleSummary(consoleCapture.getSummary());
    };
    refresh();
    const interval = setInterval(refresh, 3000);
    return () => clearInterval(interval);
  }, []);

  // Send console to Alice
  const handleSendConsole = useCallback(async () => {
    const sent = await consoleCapture.sendToAlice(`User: ${user?.email || 'unknown'}, Tab: ${activeTab}`);
    alert(sent ? 'Console log sent to Alice.' : 'The console log was not sent to Alice.');
  }, [user, activeTab]);

  // Start/stop capture
  const [captureActive, setCaptureActive] = useState(false);
  const toggleCapture = useCallback(() => {
    if (captureActive) { consoleCapture.stop(); setCaptureActive(false); }
    else { consoleCapture.start(); setCaptureActive(true); }
  }, [captureActive]);

  const tabBtn = (tab: string, label: string, count?: number) => (
    <button key={tab}
      onClick={() => setActiveTab(tab)}
      className={`px-4 py-2 text-xs font-medium border-b-2 -mb-px transition ${
        activeTab === tab
          ? 'border-blue-600 text-blue-600 dark:border-blue-400 dark:text-blue-400'
          : 'border-transparent text-gray-500 hover:text-gray-700'
      }`}
    >
      {label}{count !== undefined ? ` (${count})` : ''}
    </button>
  );

  if (loading) return <div className="p-8 text-gray-500">Loading Alice Dashboard...</div>;

  return (
    <div className="max-w-5xl mx-auto p-6">
      {/* Header */}
      <div className="flex items-center justify-between mb-6">
        <div>
          <h1 className="text-2xl font-bold text-gray-900 dark:text-white">Alice Dashboard</h1>
          <p className="text-sm text-gray-500 dark:text-gray-400 mt-1">Coaching, monitoring, and training for {user?.email || 'you'}.</p>
        </div>
        <div className="flex gap-2">
          <button onClick={toggleCapture}
            className={`px-3 py-1.5 text-xs font-medium rounded border transition ${
              captureActive ? 'bg-green-100 text-green-700 border-green-300' : 'text-gray-600 border-gray-300 hover:bg-gray-100'
            }`}>
            {captureActive ? '● Capturing' : 'Start Capture'}
          </button>
          {maySendConsole && <button onClick={handleSendConsole}
            className="px-3 py-1.5 text-xs font-medium rounded border border-blue-300 text-blue-600 hover:bg-blue-50">
            Send to Alice
          </button>}
          <button onClick={() => consoleCapture.clear()}
            className="px-3 py-1.5 text-xs font-medium rounded border border-gray-300 text-gray-500 hover:bg-gray-100">
            Clear
          </button>
        </div>
      </div>

      {/* Table of Contents */}
      <details className="mb-6 border border-gray-200 dark:border-gray-700 rounded-lg">
        <summary className="p-3 cursor-pointer hover:bg-gray-50 dark:hover:bg-gray-800 rounded-lg">
          <span className="text-sm font-bold text-gray-700 dark:text-gray-300">Table of Contents</span>
          <span className="ml-2 text-xs text-gray-400">{tabs.length} tabs · {FLOWCHART_COUNT} flowcharts · complete system reference</span>
        </summary>
        <div className="p-4 border-t border-gray-200 dark:border-gray-700 grid grid-cols-2 md:grid-cols-3 gap-3 text-xs">
          {tabs.map((item) => (
            <button key={item.tab} onClick={() => setActiveTab(item.tab)}
              className={`text-left p-2 rounded border transition ${
                activeTab === item.tab
                  ? 'border-blue-400 bg-blue-50 dark:bg-blue-900/30 dark:border-blue-600'
                  : 'border-gray-200 dark:border-gray-700 hover:bg-gray-50 dark:hover:bg-gray-800'
              }`}>
              <div className="font-medium text-gray-800 dark:text-gray-200">{item.label}</div>
              <div className="text-[10px] text-gray-500 dark:text-gray-400 mt-0.5">{item.desc}</div>
            </button>
          ))}
        </div>
      </details>

      {/* Tabs */}
      <div className="flex border-b border-gray-200 dark:border-gray-700 mb-6">
        {tabs.map((t) => tabBtn(t.tab, t.label, t.count))}
      </div>

      {/* Tab content */}

      {/* ═══ Coaching Tips ═══ */}
      {activeTab === 'coaching' && (
        <div className="space-y-4">
          {coaching?.map((setting: any) => {
            const tips = setting.config?.tips || [];
            const modelName = setting.parent_model || 'system';
            return (
              <div key={setting.id} className="border border-gray-200 dark:border-gray-700 rounded-lg p-4">
                <h3 className="text-sm font-bold text-blue-600 dark:text-blue-400 uppercase mb-2">{modelName}</h3>
                {tips.map((tip: any) => (
                  <div key={tip.id} className="mb-2 pl-3 border-l-2 border-blue-200 dark:border-blue-800">
                    <div className="text-sm font-semibold text-gray-800 dark:text-gray-200">{tip.title}</div>
                    <div className="text-xs text-gray-600 dark:text-gray-400">{tip.body}</div>
                    {safeHref(tip.link) && (
                      <a href={safeHref(tip.link)} target="_blank" rel="noopener noreferrer"
                        className="inline-block mt-1 text-xs font-medium px-3 py-1 rounded"
                        style={{ background: 'var(--db-accent)', color: 'var(--db-surface)' }}
                      >
                        {tip.link_label || tip.title}
                      </a>
                    )}
                  </div>
                ))}
                {/* Field help */}
                {setting.config?.field_help && (
                  <details className="mt-2">
                    <summary className="text-xs text-gray-500 cursor-pointer">Field help ({Object.keys(setting.config.field_help).length} fields)</summary>
                    <div className="mt-1 grid grid-cols-2 gap-1">
                      {Object.entries(setting.config.field_help).map(([field, help]: [string, any]) => (
                        <div key={field} className="text-[10px]">
                          <span className="font-semibold text-gray-700 dark:text-gray-300">{field}:</span>{' '}
                          <span className="text-gray-500">{help}</span>
                        </div>
                      ))}
                    </div>
                  </details>
                )}
              </div>
            );
          })}
          {(!coaching || coaching.length === 0) && <p className="text-sm text-gray-500">No coaching content loaded.</p>}
        </div>
      )}

      {/* ═══ Console ═══ */}
      {activeTab === 'console' && (
        <div>
          <div className="flex gap-4 mb-4 text-xs text-gray-500">
            <span>Total: {consoleSummary?.total || 0}</span>
            <span className="text-red-500">Errors: {consoleSummary?.errors || 0}</span>
            <span className="text-yellow-600">Warnings: {consoleSummary?.warns || 0}</span>
            <span>{captureActive ? '● Capturing active' : '○ Capture stopped'}</span>
          </div>
          <div className="bg-gray-900 rounded-lg p-4 max-h-96 overflow-auto font-mono text-xs">
            {consoleEntries.length === 0 && (
              <div className="text-gray-500">
                {captureActive ? 'No console entries yet. Interact with the app to generate logs.' : 'Click "Start Capture" to begin logging console output.'}
              </div>
            )}
            {consoleEntries.map((entry, i) => (
              <div key={i} className={`py-0.5 ${
                entry.level === 'error' ? 'text-red-400' :
                entry.level === 'warn' ? 'text-yellow-400' : 'text-gray-300'
              }`}>
                <span className="text-gray-600">{formatDt(entry.dt, 'datetime')}</span>{' '}
                <span className={entry.level === 'error' ? 'text-red-500' : entry.level === 'warn' ? 'text-yellow-500' : 'text-blue-400'}>
                  [{entry.level.toUpperCase()}]
                </span>{' '}
                {entry.args.join(' ').slice(0, 300)}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* ═══ Actions ═══ */}
      {activeTab === 'actions' && (
        <div>
          {actions.length === 0 && <p className="text-sm text-gray-500">No open actions are assigned to you.</p>}
          {actionTotal > actions.length && <p className="text-xs text-gray-500 mb-2">The first {actions.length} of {actionTotal}, highest priority first.</p>}
          <div className="space-y-2">
            {actions.map((action: any) => (
              <div key={action.id} className="flex items-center gap-3 p-3 border border-gray-200 dark:border-gray-700 rounded-lg">
                <div className="w-2 h-2 rounded-full" style={{ background: priorityColor(action.priority) }} />
                <div className="flex-1">
                  <div className="text-sm font-medium text-gray-800 dark:text-gray-200">
                    {typeof action.action === 'object' ? action.action.en : action.action}
                  </div>
                  <div className="text-[10px] text-gray-500">
                    {action.project_name} · {action.kanban_column} · Priority <ValueLabel model="action" field="priority" value={action.priority} />
                  </div>
                </div>
                {action.percent_complete > 0 && (
                  <span className="text-xs text-blue-600 font-semibold">{action.percent_complete}%</span>
                )}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* ═══ Flow (flowcharts + training documents) ═══ */}
      {activeTab === 'training' && (
        <div className="space-y-4">
          {/* ── Flowcharts ── */}
          <details open className="border border-indigo-200 dark:border-indigo-800 rounded-lg">
            <summary className="p-3 cursor-pointer bg-indigo-50 dark:bg-indigo-900/30 rounded-t-lg">
              <span className="text-sm font-bold text-indigo-700 dark:text-indigo-300">Commerce Flowcharts</span>
              <span className="ml-2 text-xs text-indigo-500">{FLOWCHART_COUNT} charts — WC3/R25 complete system</span>
            </summary>
            <div className="p-4 border-t border-indigo-200 dark:border-indigo-800">
              {FLOWCHARTS.map((section) => (
                <div key={section.title} className="mb-3">
                  <h4 className="text-xs font-bold text-gray-500 dark:text-gray-400 uppercase tracking-wider mb-1">{section.title}</h4>
                  <table className="w-full text-xs">
                    <tbody>
                      {section.charts.map((chart) => (
                        <tr key={chart.file} className="border-b border-gray-100 dark:border-gray-800 hover:bg-gray-50 dark:hover:bg-gray-800/50">
                          <td className="py-1.5 pr-3">
                            <a href={`${WCHQ_URL}/static/training/flowcharts/${chart.file}.pdf`} target="_blank" rel="noopener noreferrer"
                               className="text-indigo-600 dark:text-indigo-400 hover:underline font-medium">
                              {chart.name}
                            </a>
                          </td>
                          <td className="py-1.5 text-gray-500 dark:text-gray-400">{chart.desc}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ))}
            </div>
          </details>

          {/* ── Training Documents ── */}
          {trainingDocs.map((doc: any) => (
            <details key={doc.id} className="border border-gray-200 dark:border-gray-700 rounded-lg">
              <summary className="p-3 cursor-pointer hover:bg-gray-50 dark:hover:bg-gray-800">
                <span className="text-sm font-medium text-gray-800 dark:text-gray-200">{doc.name}</span>
                {doc.description && <span className="ml-2 text-xs text-gray-500">{doc.description}</span>}
              </summary>
              <div className="p-4 border-t border-gray-200 dark:border-gray-700 prose prose-sm dark:prose-invert max-w-none">
                <pre className="whitespace-pre-wrap text-xs text-gray-700 dark:text-gray-300">{doc.body}</pre>
              </div>
            </details>
          ))}
        </div>
      )}

      {/* ═══ System Health ═══ */}
      {activeTab === 'health' && (
        <div className="grid grid-cols-2 gap-4">
          <div className="border border-gray-200 dark:border-gray-700 rounded-lg p-4">
            <h3 className="text-sm font-bold text-gray-700 dark:text-gray-300 mb-2">Console Health</h3>
            <div className="space-y-1 text-xs">
              <div className="flex justify-between"><span>Total entries</span><span>{consoleSummary?.total || 0}</span></div>
              <div className="flex justify-between text-red-500"><span>Errors</span><span>{consoleSummary?.errors || 0}</span></div>
              <div className="flex justify-between text-yellow-600"><span>Warnings</span><span>{consoleSummary?.warns || 0}</span></div>
              <div className="flex justify-between"><span>Capture</span><span>{captureActive ? 'Active' : 'Stopped'}</span></div>
            </div>
          </div>
          <div className="border border-gray-200 dark:border-gray-700 rounded-lg p-4">
            <h3 className="text-sm font-bold text-gray-700 dark:text-gray-300 mb-2">Last 5 Console Events</h3>
            <div className="space-y-1 text-[10px] font-mono">
              {(consoleSummary?.last5 || []).map((e: ConsoleEntry, i: number) => (
                <div key={i} className={e.level === 'error' ? 'text-red-500' : e.level === 'warn' ? 'text-yellow-600' : 'text-gray-500'}>
                  {e.args.join(' ').slice(0, 100)}
                </div>
              ))}
            </div>
          </div>
          <div className="border border-gray-200 dark:border-gray-700 rounded-lg p-4">
            <h3 className="text-sm font-bold text-gray-700 dark:text-gray-300 mb-2">My Open Actions</h3>
            <div className="text-2xl font-bold text-blue-600">{actionTotal}</div>
            <div className="text-xs text-gray-500">assigned to you</div>
          </div>
          <div className="border border-gray-200 dark:border-gray-700 rounded-lg p-4">
            <h3 className="text-sm font-bold text-gray-700 dark:text-gray-300 mb-2">Training Progress</h3>
            <div className="text-2xl font-bold text-green-600">{trainingDocs.length}</div>
            <div className="text-xs text-gray-500">documents available</div>
          </div>
        </div>
      )}

      {/* ═══ LLM Config — one wc:ai Setting per internal agent ═══ */}
      {activeTab === 'llm' && mayEditAgents && (
        <div className="space-y-4">
          <div className="border border-gray-200 dark:border-gray-700 rounded-lg p-4">
            <div className="flex items-center gap-2 mb-4">
              <h3 className="text-sm font-bold text-gray-700 dark:text-gray-300">Internal AI agents</h3>
              <select value={aiIndex} onChange={(e) => setAiIndex(Number(e.target.value))}
                className="px-2 py-1 text-sm rounded border border-gray-300 dark:border-gray-600 dark:bg-gray-800">
                {aiAgents.map((a, i) => <option key={a.id} value={i}>{a.name || a.ida}</option>)}
              </select>
              <input type="text" value={newAgent} onChange={(e) => setNewAgent(e.target.value.toLowerCase().replace(/[^a-z0-9_-]/g, ''))}
                placeholder="new agent name" className="ml-auto px-2 py-1 text-sm rounded border border-gray-300 dark:border-gray-600 dark:bg-gray-800" />
              <button disabled={!newAgent || aiAgents.some((a) => a.ida === `ai-${newAgent}`)}
                onClick={async () => {
                  try {
                    const made = await createRecord('setting', {
                      purpose: 'wc:ai', ida: `ai-${newAgent}`, name: newAgent, scope: 'system',
                      config: { agent: newAgent, endpoint: '', model: '', timeout: 120, system_prompt: '' },
                    }) as any;
                    const record = made?.record || made;
                    setAiAgents((list) => [...list, record]);
                    setAiIndex(aiAgents.length);
                    setNewAgent('');
                  } catch { alert('Could not add the agent (only a superuser changes Settings).'); }
                }}
                className="px-3 py-1 text-sm rounded bg-gray-600 text-white disabled:opacity-40">Add agent</button>
            </div>
            {!llmConfig && <p className="text-sm text-gray-500">No internal agent defined.</p>}
            {llmConfig && (<>
            <div className="grid grid-cols-2 gap-4">
              <div>
                <label className="block text-[10px] font-semibold text-gray-500 uppercase mb-1">Model</label>
                <input type="text" value={llmConfig.model || ""} onChange={(e) => setLlmConfig({ ...llmConfig, model: e.target.value })}
                  className="w-full px-3 py-2 text-sm rounded border border-gray-300 dark:border-gray-600 dark:bg-gray-800" placeholder="gpt-oss:20b" />
              </div>
              <div>
                <label className="block text-[10px] font-semibold text-gray-500 uppercase mb-1">Endpoint URL (empty: this instance’s LLM)</label>
                <input type="text" value={llmConfig.endpoint || ""} onChange={(e) => setLlmConfig({ ...llmConfig, endpoint: e.target.value })}
                  className="w-full px-3 py-2 text-sm rounded border border-gray-300 dark:border-gray-600 dark:bg-gray-800" placeholder="http://localhost:11434" />
              </div>
              <div>
                <label className="block text-[10px] font-semibold text-gray-500 uppercase mb-1">Temperature</label>
                <input type="number" step="0.1" min="0" max="2" value={llmConfig.temperature ?? ""} onChange={(e) => setLlmConfig({ ...llmConfig, temperature: e.target.value === "" ? null : parseFloat(e.target.value) })}
                  className="w-full px-3 py-2 text-sm rounded border border-gray-300 dark:border-gray-600 dark:bg-gray-800" placeholder="model default" />
              </div>
              <div>
                <label className="block text-[10px] font-semibold text-gray-500 uppercase mb-1">Max Tokens</label>
                <input type="number" value={llmConfig.max_tokens ?? ""} onChange={(e) => setLlmConfig({ ...llmConfig, max_tokens: e.target.value === "" ? null : parseInt(e.target.value) })}
                  className="w-full px-3 py-2 text-sm rounded border border-gray-300 dark:border-gray-600 dark:bg-gray-800" placeholder="model default" />
              </div>
              <div>
                <label className="block text-[10px] font-semibold text-gray-500 uppercase mb-1">Timeout (seconds)</label>
                <input type="number" value={llmConfig.timeout ?? 120} onChange={(e) => setLlmConfig({ ...llmConfig, timeout: parseInt(e.target.value) || 120 })}
                  className="w-full px-3 py-2 text-sm rounded border border-gray-300 dark:border-gray-600 dark:bg-gray-800" />
              </div>
              <div className="col-span-2">
                <label className="block text-[10px] font-semibold text-gray-500 uppercase mb-1">System Prompt (who the agent is)</label>
                <textarea value={llmConfig.system_prompt || ''} onChange={(e) => setLlmConfig({ ...llmConfig, system_prompt: e.target.value })}
                  rows={4} className="w-full px-3 py-2 text-sm rounded border border-gray-300 dark:border-gray-600 dark:bg-gray-800" />
              </div>
            </div>
            <p className="mt-3 text-xs text-gray-500">Outside agents (other companies' AI, hosted models with keys) are Connections, not agents here: a Connection holds the key and the permissions it is given.</p>
            <div className="flex justify-end gap-2 mt-4">
              <button onClick={async () => {
                setLlmSaving(true);
                try {
                  await saveRecord('setting', { id: aiAgents[aiIndex].id, config: llmConfig });
                  alert(`${aiAgents[aiIndex].name || 'Agent'} saved; the next conversation uses it.`);
                } catch { alert('Failed to save (only a superuser changes Settings).'); }
                finally { setLlmSaving(false); }
              }}
                disabled={llmSaving}
                className="px-4 py-2 text-sm font-medium rounded bg-blue-600 text-white hover:bg-blue-700 disabled:opacity-50">
                {llmSaving ? 'Saving...' : 'Save'}
              </button>
            </div>
            </>)}
          </div>
        </div>
      )}

      {/* ═══ Quiz ═══ */}
      {activeTab === 'quiz' && (
        <Suspense fallback={<div className="p-4 text-sm text-gray-500">Loading Quiz...</div>}>
          <AliceQuiz quizSets={quizSets} />
        </Suspense>
      )}

      {/* ═══ Library ═══ */}
      {activeTab === 'library' && (
        <div className="p-4 space-y-4 text-sm">
          <h3 className="text-lg font-bold text-gray-800 dark:text-gray-200">Library Management</h3>
          <p className="text-gray-500 text-xs">
            Alice manages file uploads, local storage, and secure cloud transfer via Celery tasks.
          </p>

          {/* Upload */}
          <div className="border border-gray-200 dark:border-gray-700 rounded-lg p-4">
            <h4 className="text-sm font-bold text-gray-700 dark:text-gray-300 mb-3">Upload Files</h4>
            <div className="flex gap-2 items-center">
              <input type="file" multiple
                className="text-xs text-gray-600 dark:text-gray-400 file:mr-3 file:py-1.5 file:px-3 file:rounded-lg file:border-0 file:text-xs file:font-medium file:bg-blue-50 file:text-blue-700 dark:file:bg-blue-900/40 dark:file:text-blue-400 hover:file:bg-blue-100"
                onChange={async (e) => {
                  const files = e.target.files;
                  if (!files?.length) return;
                  try {
                    const { default: apiClient } = await import('@/api/axios');
                    for (const file of Array.from(files)) {
                      const formData = new FormData();
                      formData.append('file', file);
                      formData.append('purpose', 'attachment');
                      await apiClient.post('/wcapi/upload/', formData, {
                        headers: { 'Content-Type': 'multipart/form-data' },
                      });
                    }
                    alert(`${files.length} file(s) uploaded successfully.`);
                  } catch {
                    alert('Upload failed.');
                  }
                }}
              />
            </div>
            <p className="mt-2 text-[10px] text-gray-400">
              Photos, videos, PDFs, spreadsheets. Each file becomes a Document record.
              Small files (&lt;5MB) stored inline. Larger files stored on filesystem.
            </p>
          </div>

          {/* Celery Tasks */}
          <div className="border border-gray-200 dark:border-gray-700 rounded-lg p-4">
            <h4 className="text-sm font-bold text-gray-700 dark:text-gray-300 mb-3">Alice Celery Tasks — Library Pipeline</h4>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              {[
                { name: 'Virus Scan', beat: 'Every 1 min', desc: 'Scan new uploads. status → scanned or virus_detected.', status: 'active' },
                { name: 'Thumbnail Generation', beat: 'Every 1 min', desc: 'Generate 200×200 thumbnails for images and video first-frames.', status: 'active' },
                { name: 'Cloud Transfer', beat: 'Async', desc: 'Upload verified files to secure cloud library. Set path.remote_url.', status: 'active' },
                { name: 'Transfer Verify', beat: 'Every 2 min', desc: 'Checksum match: local == remote. Trigger cleanup on match.', status: 'active' },
                { name: 'Local Cleanup', beat: 'Async', desc: 'Delete local copy after verified transfer. status → archived.', status: 'active' },
                { name: 'Failed Monitor', beat: 'Every 5 min', desc: 'Find stuck transfers (> 2 hours). Retry or write FAULT file.', status: 'active' },
                { name: 'Dedup Scan', beat: 'Every 5 min', desc: 'Catch duplicates that slipped past upload-time checksum check.', status: 'active' },
              ].map((task) => (
                <div key={task.name} className="border border-gray-200 dark:border-gray-700 rounded-lg p-3 bg-white dark:bg-gray-800">
                  <div className="flex justify-between items-start mb-1">
                    <span className="font-semibold text-gray-800 dark:text-gray-200 text-xs">{task.name}</span>
                    <span className="text-[10px] px-2 py-0.5 rounded-full font-bold bg-green-100 text-green-700 dark:bg-green-900 dark:text-green-300">
                      {task.beat}
                    </span>
                  </div>
                  <p className="text-[10px] text-gray-500 dark:text-gray-400">{task.desc}</p>
                </div>
              ))}
            </div>
          </div>

          {/* Status Lifecycle */}
          <div className="border border-gray-200 dark:border-gray-700 rounded-lg p-4">
            <h4 className="text-sm font-bold text-gray-700 dark:text-gray-300 mb-3">Document Status Lifecycle</h4>
            <div className="flex items-center gap-1 text-xs flex-wrap">
              {['uploaded', 'scanned', 'transferring', 'archived'].map((step, i) => (
                <React.Fragment key={step}>
                  {i > 0 && <span className="text-gray-300 dark:text-gray-600">→</span>}
                  <span className="px-3 py-1 rounded-full bg-blue-100 text-blue-700 dark:bg-blue-900/40 dark:text-blue-400 font-medium">
                    {step}
                  </span>
                </React.Fragment>
              ))}
              <span className="ml-4 text-gray-300 dark:text-gray-600">|</span>
              <span className="px-3 py-1 rounded-full bg-red-100 text-red-700 dark:bg-red-900/40 dark:text-red-400 font-medium ml-2">
                virus_detected
              </span>
            </div>
          </div>

          {/* Sovereignty note */}
          <div className="p-3 bg-green-50 dark:bg-green-900/20 border border-green-200 dark:border-green-800 rounded-lg">
            <p className="text-xs text-green-700 dark:text-green-300">
              <strong>Sovereignty:</strong> Files belong to the user, not WebClerk. Cloud transfer is convenience, not dependency.
              Local-only mode works indefinitely. Users can export or permanently delete files at any time.
              No vendor lock-in. Encrypted at rest. Signed URLs for access — no permanent public links.
            </p>
          </div>

          {/* Parent linkage */}
          <details className="border border-gray-200 dark:border-gray-700 rounded-lg">
            <summary className="p-3 cursor-pointer hover:bg-gray-50 dark:hover:bg-gray-800">
              <span className="text-sm font-medium text-gray-700 dark:text-gray-300">File Attachments — Parent Linkage</span>
            </summary>
            <div className="p-4 border-t border-gray-200 dark:border-gray-700 text-xs text-gray-500 dark:text-gray-400">
              <p className="mb-2">Files attach to any WC3 model through <code>refs.parent</code>:</p>
              <div className="grid grid-cols-2 gap-2 mt-2">
                {[
                  { model: 'Order', examples: 'Custom specs, signed POs' },
                  { model: 'Invoice', examples: 'Proof of delivery, signed receipts' },
                  { model: 'Contact', examples: 'Profile photos, business cards, ID scans' },
                  { model: 'Item', examples: 'Product photos, spec sheets, certificates' },
                  { model: 'Action', examples: 'Task evidence, inspection photos, site photos' },
                  { model: 'Project', examples: 'Plans, drawings, progress photos' },
                ].map((p) => (
                  <div key={p.model} className="border border-gray-200 dark:border-gray-700 rounded p-2">
                    <span className="font-semibold text-gray-700 dark:text-gray-300">{p.model}</span>
                    <span className="ml-2 text-gray-400">{p.examples}</span>
                  </div>
                ))}
              </div>
            </div>
          </details>
        </div>
      )}

      {/* ═══ Data Quality ═══ */}
      {activeTab === 'data-quality' && (
        <div className="p-4 space-y-4 text-sm">
          <h3 className="text-lg font-bold text-gray-800 dark:text-gray-200">Data Quality — Automated Tasks</h3>
          {/* What the tasks are. No Run button here: no request to the server would start one. */}
          <p className="text-gray-500 text-xs">Three-tier processing: algorithms → Alice LLM → general LLM.</p>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {[
              { name: 'Phone Normalization', desc: 'Strip to digits + country code. Display formatted per nation.', schedule: 'On import + weekly', tier: 1 },
              { name: 'Email Scrubbing', desc: 'Detect garbled emails, OCR errors, concatenated phone+email. Move invalid to config.scrubbed.', schedule: 'On import + weekly', tier: 1 },
              { name: 'Zip/Postal Formatting', desc: 'Normalize to digits (US) or standard format per country.', schedule: 'On import + weekly', tier: 1 },
              { name: 'Dedup Scan', desc: 'Find duplicate records by name, email, phone, or company. Score and group for review.', schedule: 'On import + monthly', tier: 1 },
              { name: 'Email Validation', desc: 'ZeroBounce or other provider — validate deliverability, set health_rating.', schedule: 'On demand + quarterly', tier: 1 },
              { name: 'Address Verification', desc: 'SmartyStreets/USPS — standardize and verify mailing addresses.', schedule: 'On demand', tier: 1 },
              { name: 'OCR Pattern Learning', desc: 'Learn card reader garble patterns from this installation\'s data.', schedule: 'After dedup merges', tier: 2 },
              { name: 'Company → Email Mapping', desc: 'Learn which email domain each company uses for smart dedup suggestions.', schedule: 'Nightly', tier: 2 },
              { name: 'Name Fuzzy Matching', desc: 'Bill/William, Bob/Robert, nicknames. Suggest merges Alice\'s LLM recognizes.', schedule: 'Monthly', tier: 2 },
              { name: 'Unknown Format Resolution', desc: 'New country formats, unknown domains. Calls general LLM when Alice is unsure.', schedule: 'On flag only', tier: 3 },
            ].map((task, i) => (
              <div key={i} className="border border-gray-200 dark:border-gray-700 rounded-lg p-3 bg-white dark:bg-gray-800">
                <div className="flex justify-between items-start mb-1">
                  <span className="font-semibold text-gray-800 dark:text-gray-200">{task.name}</span>
                  <span className={`text-[10px] px-2 py-0.5 rounded-full font-bold ${
                    task.tier === 1 ? 'bg-green-100 text-green-700 dark:bg-green-900 dark:text-green-300' :
                    task.tier === 2 ? 'bg-blue-100 text-blue-700 dark:bg-blue-900 dark:text-blue-300' :
                    'bg-purple-100 text-purple-700 dark:bg-purple-900 dark:text-purple-300'
                  }`}>Tier {task.tier}</span>
                </div>
                <p className="text-xs text-gray-500 dark:text-gray-400 mb-2">{task.desc}</p>
                <div className="flex justify-between items-center">
                  <span className="text-[10px] text-gray-400">{task.schedule}</span>
                </div>
              </div>
            ))}
          </div>

          <div className="mt-4 p-3 bg-yellow-50 dark:bg-yellow-900/20 border border-yellow-200 dark:border-yellow-800 rounded-lg">
            <p className="text-xs text-yellow-700 dark:text-yellow-300">
              <strong>The rule:</strong> Tier 1 always runs silently. Tier 2 runs on what Tier 1 can't resolve. Tier 3 never runs without asking.
              Every transformation preserves the original in <code>config</code>. Nothing is lost. Every action is reversible.
            </p>
          </div>
        </div>
      )}

      {/* ═══ Import Data ═══ */}
      {activeTab === 'import' && (
        <div className="space-y-4">
          {/* ── How it works ── */}
          <div className="p-3 bg-indigo-50 dark:bg-indigo-900/20 border border-indigo-200 dark:border-indigo-800 rounded-lg">
            <p className="text-xs text-indigo-700 dark:text-indigo-300">
              <strong>Import pipeline:</strong> Alice examines the data → maps columns using learned lessons → produces a bundle.json outside WC3 → Athena reviews for hidden harms → you sign off → bundle enters WC3 through the Connection sync pipeline. All transformation happens outside WC3. Alice gets smarter with each import via lessons stored on the Connection record.
            </p>
          </div>

          {/* ── Lessons & instructions ── */}
          <details className="border border-gray-200 dark:border-gray-700 rounded-lg">
            <summary className="p-3 cursor-pointer hover:bg-gray-50 dark:hover:bg-gray-800">
              <span className="text-sm font-medium text-gray-700 dark:text-gray-300">Connection Lessons & Instructions</span>
              <span className="ml-2 text-xs text-gray-400">What Alice has learned per source</span>
            </summary>
            <div className="p-4 border-t border-gray-200 dark:border-gray-700 text-xs text-gray-500 dark:text-gray-400">
              <p className="mb-2">Each Connection record with <code>channel: "import"</code> stores:</p>
              <ul className="list-disc list-inside space-y-1">
                <li><strong>config.import_config.lessons[]</strong> — column mappings Alice learned from successful imports</li>
                <li><strong>config.import_config.user_instructions[]</strong> — rules you gave Alice (e.g., "skip blank UPC rows")</li>
                <li><strong>config.import_config.column_map</strong> — confirmed source→field mappings</li>
                <li><strong>config.import_config.skip_rules</strong> — conditions that skip rows</li>
              </ul>
              <p className="mt-2">Alice reads these before every import. She gets smarter per source. View/edit in databrowser → Connection.</p>
            </div>
          </details>
        </div>
      )}

      {/* ═══ Reference: the one place for it; no tab repeats it (Bill, 2027-01-01) ═══ */}
      {activeTab === 'reference' && (<>
      <div className="space-y-2">
        <HeldDocuments />
      </div>

      {/* ═══ How to Extend Alice (legacy inline — will migrate to Document) ═══ */}
      <div className="mt-8 border border-gray-200 dark:border-gray-700 rounded-lg p-5 bg-gray-50 dark:bg-gray-800">
        <h3 className="text-sm font-bold text-blue-600 dark:text-blue-400 mb-3">How to Extend Alice</h3>
        <div className="text-xs text-gray-600 dark:text-gray-400 space-y-2">
          <p><strong>Add coaching tips:</strong> Add them to the model's definition (its wc:model Setting, config.help: tips and fields). Alice shows them when users work with that model, and WCHQ distributes them to connected instances.</p>
          <p><strong>Submit training documents:</strong> Create Document records with target_model="system" and status="published". They appear in the Flow tab.</p>
          <p><strong>Create onboarding actions:</strong> Create Action records with project_name="Alice Onboarding". New users see these as their getting-started checklist.</p>
          <p><strong>Teach Alice field behaviors:</strong> Update the field_access Setting for any model to add field_behaviors — Alice uses these to know which fields are emails (mailto), phones (tel), addresses (map), selects, lookups, etc.</p>
          <p><strong>Improve column widths:</strong> Alice watches what column widths users set and refines her recommendations. The column_widths Setting (purpose="wc:ui") is synced from WCHQ.</p>
          <p><strong>Configure her LLM:</strong> Use the LLM Config tab to set Alice's AI provider, model, endpoint, and system prompt. Local Ollama models work offline. Cloud providers (OpenAI, Anthropic) need API keys.</p>
          <p><strong>Ask Alice questions:</strong> Use the "Ask Alice" input below. Questions are saved as pending items. Alice reviews and responds during her coaching cycle. Over time, she learns what users need help with.</p>
          <p><strong>Capture console logs:</strong> Click "Start Capture" to log browser console output.{maySendConsole && ' Click "Send to Alice" to share errors and warnings. Alice uses this to identify common problems and coach proactively.'}</p>
          <p><strong>Connect external APIs via MCP:</strong> Alice can connect to external services through MCP (Model Context Protocol) servers. See the MCP guide below.</p>
        </div>
      </div>

      {/* ═══ MCP Server Guide ═══ */}
      <div className="mt-4 border border-gray-200 dark:border-gray-700 rounded-lg p-5">
        <details>
          <summary className="text-sm font-bold text-purple-600 dark:text-purple-400 cursor-pointer">MCP Server Integration Guide — Connect External APIs to Alice</summary>
          <div className="mt-4 text-xs text-gray-600 dark:text-gray-400 space-y-3">
            <p>MCP (Model Context Protocol) lets Alice and Claude Code connect to external APIs as tool providers. Each MCP server exposes tools that the LLM can call — like querying a database, sending an email, or checking inventory from a third-party system.</p>

            <h4 className="font-bold text-gray-800 dark:text-gray-200 mt-4">1. What is an MCP Server?</h4>
            <p>An MCP server is a small program that speaks the MCP protocol (JSON-RPC over stdio or HTTP). It advertises tools (functions) that an LLM can call.</p>

            <h4 className="font-bold text-gray-800 dark:text-gray-200 mt-4">2. How to Create an MCP Server for Your API</h4>
            <pre className="bg-gray-100 dark:bg-gray-900 p-3 rounded text-[10px] overflow-auto">{`# my_api_mcp.py — MCP server for your external API
import json, sys

def handle_request(request):
    method = request.get("method")

    if method == "tools/list":
        return {"tools": [
            {"name": "check_shipping_rate",
             "description": "Get shipping rate for a package",
             "inputSchema": {
                 "type": "object",
                 "properties": {
                     "weight_lbs": {"type": "number"},
                     "zip_from": {"type": "string"},
                     "zip_to": {"type": "string"},
                 },
                 "required": ["weight_lbs", "zip_from", "zip_to"]
             }},
        ]}

    if method == "tools/call":
        tool = request["params"]["name"]
        args = request["params"]["arguments"]
        if tool == "check_shipping_rate":
            # Call your actual API here
            rate = call_shipping_api(args["weight_lbs"],
                                     args["zip_from"],
                                     args["zip_to"])
            return {"content": [{"type": "text",
                                 "text": json.dumps(rate)}]}

# Main loop — reads JSON-RPC from stdin, writes to stdout
for line in sys.stdin:
    request = json.loads(line)
    response = handle_request(request)
    response["id"] = request.get("id")
    sys.stdout.write(json.dumps(response) + "\\n")
    sys.stdout.flush()`}</pre>

            <h4 className="font-bold text-gray-800 dark:text-gray-200 mt-4">3. Register in Claude Code Settings</h4>
            <pre className="bg-gray-100 dark:bg-gray-900 p-3 rounded text-[10px] overflow-auto">{`// ~/.claude/settings.json
{
  "mcpServers": {
    "shipping": {
      "command": "python3",
      "args": ["/path/to/my_api_mcp.py"],
      "env": {"API_KEY": "your-key-here"}
    }
  }
}`}</pre>

            <h4 className="font-bold text-gray-800 dark:text-gray-200 mt-4">4. Common API Integrations</h4>
            <div className="grid grid-cols-2 gap-2 mt-2">
              <div className="border border-gray-200 dark:border-gray-700 rounded p-2">
                <div className="font-semibold text-gray-700 dark:text-gray-300">Tax APIs</div>
                <div className="text-[10px] text-gray-500">Avalara, TaxJar — calculate sales tax by jurisdiction. Create MCP server that wraps their REST API.</div>
              </div>
              <div className="border border-gray-200 dark:border-gray-700 rounded p-2">
                <div className="font-semibold text-gray-700 dark:text-gray-300">Shipping APIs</div>
                <div className="text-[10px] text-gray-500">UPS, FedEx, USPS — get rates, create labels, track packages. One MCP server per carrier or unified.</div>
              </div>
              <div className="border border-gray-200 dark:border-gray-700 rounded p-2">
                <div className="font-semibold text-gray-700 dark:text-gray-300">Cash Gateways</div>
                <div className="text-[10px] text-gray-500">Stripe, PayPal — process cash, check status. MCP server wraps their SDK.</div>
              </div>
              <div className="border border-gray-200 dark:border-gray-700 rounded p-2">
                <div className="font-semibold text-gray-700 dark:text-gray-300">Time Tracking</div>
                <div className="text-[10px] text-gray-500">Toggl, Harvest, Clockify — pull time entries for work orders. Replaces built-in time tracking (GAP-13).</div>
              </div>
              <div className="border border-gray-200 dark:border-gray-700 rounded p-2">
                <div className="font-semibold text-gray-700 dark:text-gray-300">Email/SMS</div>
                <div className="text-[10px] text-gray-500">SendGrid, Twilio — send notifications, order confirmations. MCP server wraps their API.</div>
              </div>
              <div className="border border-gray-200 dark:border-gray-700 rounded p-2">
                <div className="font-semibold text-gray-700 dark:text-gray-300">Currency Rates</div>
                <div className="text-[10px] text-gray-500">Open Exchange Rates, Fixer — live exchange rates for multi-currency transactions.</div>
              </div>
            </div>

            <h4 className="font-bold text-gray-800 dark:text-gray-200 mt-4">5. Alice Using MCP Tools</h4>
            <p>When Alice has her own LLM (configured in LLM Config tab), she can call MCP tools to:</p>
            <ul className="list-disc pl-5 space-y-1">
              <li>Check shipping rates before confirming an order</li>
              <li>Calculate tax for a customer's jurisdiction</li>
              <li>Pull time entries from Toggl for work order costing</li>
              <li>Send order confirmation emails via SendGrid</li>
              <li>Convert currency amounts using live exchange rates</li>
              <li>Look up product data from vendor catalogs via DynamicCatalogs</li>
            </ul>
            <p className="mt-2">Each MCP server is a Connection record in WebClerk — syncable from WCHQ, auditable, and governed by the same RBAC rules as everything else.</p>

            <h4 className="font-bold text-gray-800 dark:text-gray-200 mt-4">6. The Agent Architecture</h4>
            <p>Each agent has a specific domain. They coordinate through MCP tools and wcapi notes — never by sharing database connections or bypassing the single gate.</p>
            <pre className="bg-gray-100 dark:bg-gray-900 p-2 rounded text-[10px] overflow-auto mt-1">{`┌─────────────┐    MCP     ┌──────────────┐    MCP     ┌─────────────┐
│  Claude Code │◄─────────►│    Allie     │◄─────────►│   Alice     │
│  (dev tools) │           │ (cross-domain│           │ (commerce   │
│              │           │  memory)     │           │  coaching)  │
└──────────────┘           └──────────────┘           └──────┬──────┘
                                                            │ wcapi
                                                     ┌──────▼──────┐
                                                     │  WebClerk   │
                                                     │  Database   │
                                                     └──────┬──────┘
                                                            │ sync
                                                     ┌──────▼──────┐
                                                     │    WCHQ     │
                                                     │  (cloud)    │
                                                     └─────────────┘`}</pre>
            <p className="mt-2">To add another agent, follow the same pattern. Each gets an MCP server, a facet for memory, and communicates through wcapi.</p>
          </div>
        </details>
      </div>
      </>)}

      {/* ═══ Parades ═══ */}
      {activeTab === 'parades' && (
        <div className="space-y-4">
          <div className="p-3 bg-gray-50 dark:bg-gray-800/50 border border-gray-200 dark:border-gray-700 rounded-lg">
            <p className="text-xs text-gray-600 dark:text-gray-400">
              <strong>Layout Parades.</strong> Review every model's layouts in DataBrowser.
              Click any parade to open it. Use for training video prep and quality review.
            </p>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {[
              { label: 'Parade: List', desc: "Each model's list as users see it", url: '/parade-list' },
              { label: 'Parade: Form', desc: "Each model's form on its first record; flip to Detail", url: '/parade-form' },
              { label: 'Parade: Print', desc: 'Every printed document with sample data', url: '/parade-print' },
              { label: 'Panel layouts', desc: 'db.panel columns for every linked record panel', url: '/parade-component?type=panel' },
              { label: 'Form layouts', desc: 'db.form layouts — the sections as data', url: '/parade-component?type=form' },
              { label: 'Detail layouts', desc: 'db.detail field order (staff)', url: '/parade-component?type=detail' },
              { label: 'List layouts', desc: 'db.list column order for all list views', url: '/parade-component?type=list' },
              { label: 'Card layouts', desc: 'db.card layouts for Kanban and compact views', url: '/parade-component?type=card' },
              { label: 'Layout Audit', desc: 'Coverage report — which models have which layouts', url: '/parade-layout' },
            ].map((p) => (
              <button key={p.label}
                onClick={() => ensureWindow(p.url, p.label)}
                className="text-left p-4 rounded-lg border border-gray-200 dark:border-gray-700 hover:bg-blue-50 dark:hover:bg-blue-900/20 hover:border-blue-300 transition">
                <div className="text-sm font-medium text-gray-800 dark:text-gray-200">{p.label}</div>
                <div className="text-[11px] text-gray-500 dark:text-gray-400 mt-1">{p.desc}</div>
              </button>
            ))}
          </div>
        </div>
      )}

      {/* ═══ Ask Alice ═══ */}
      <div className="mt-8 border-t border-gray-200 dark:border-gray-700 pt-4">
        <div className="flex gap-2">
          <input type="text" placeholder="Ask Alice anything..."
            value={askText} onChange={(e) => setAskText(e.target.value)}
            onKeyDown={async (e) => {
              if (e.key === 'Enter' && askText.trim()) {
                try {
                  await askAlice(askText);
                  setAskText('');
                  alert('Question sent to Alice. She will respond in her next review.');
                } catch { alert('Failed to send question.'); }
              }
            }}
            className="flex-1 px-4 py-2 text-sm rounded-lg border border-gray-300 dark:border-gray-600 dark:bg-gray-800 dark:text-gray-200"
          />
          <button onClick={async () => {
            if (!askText.trim()) return;
            try {
              await askAlice(askText);
              setAskText('');
              alert('Question sent to Alice.');
            } catch { alert('Failed to send.'); }
          }}
            className="px-4 py-2 text-sm font-medium rounded-lg bg-blue-600 text-white hover:bg-blue-700">
            Ask
          </button>
        </div>
        <p className="text-[10px] text-gray-400 mt-1">Questions are saved as pending items. Alice reviews and responds during her next coaching cycle.</p>
      </div>
    </div>
  );
}
