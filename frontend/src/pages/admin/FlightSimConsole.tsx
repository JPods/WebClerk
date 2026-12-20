/**
 * FlightSimConsole -- Flight Simulator training page.
 *
 * Renders inside the standard app shell (sidebar, topbar).
 *
 * Initial state: simulation select list — user picks which sim to run.
 * After selection: left panel shows transaction array (db.column via DbColumns),
 * right panel shows the record's form (db.form).
 *
 * Data-driven: transaction array from manage action (get_flight_transactions).
 * Form from existing TransactionDetail (form layout Settings).
 *
 * LastChecked: 2026-08-18 | WhereUsed: /flight-simulator | WhoCreated: Bill+Claude
 */
import React, { useEffect, useState, useCallback, useRef, Suspense } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { manageAction, createRecord } from "../../api/wcapi";
import { FaSync } from "react-icons/fa";
import "./FlightSimConsole.css";
import { formatCurrency } from "@/utils/stringUtils";

const DbForm = React.lazy(() => import("../../components/common/DbForm"));
import { getRecords } from "@/api/wcapi";
import JournalEntriesPanel, { type JournalDoc } from "./JournalEntriesPanel";
import FloatingSteps from "./FloatingSteps";
import ExerciseRunner, { startExercise } from "./exercise/ExerciseRunner";
import { settingToExercise, type Exercise, type NamedRecord, type Started } from "./exercise/exerciseScript";
import { fetchBackendSystemInfo } from "@/utils/dataSetInfo";
import { refusalMessage } from "@/hooks/useRecordForm";
import { useWindowManager } from "@/context/WindowManagerContext";
import { getModelDetailPath, getModelWindowTitle } from "@/apps/common/components/panels/getModelDetailPath";

/* ------------------------------------------------------------------ */
/*  Types                                                              */
/* ------------------------------------------------------------------ */

interface TransactionRow {
  id: string;
  type: "item" | "quote_line" | "order_line" | "invoice_line" | "purchase_line" | "workorder_line" | "pending";
  label: string;
  on_hand: number | string;
  on_qt: number | string;
  on_so: number | string;
  on_po: number | string;
  on_wo: number | string;
  available: number | string;
  gl_summary: string;
  model?: string;
  record_id?: number;
  processed?: boolean;
  /** Hover text: what the line carries, or why the pending record exists. */
  hint?: string;
  /** Parent document ida (line rows) */
  ida?: string;
  [key: string]: unknown;
}

interface CashRow {
  type: "cash" | "cash-application";
  label: string;
  model?: string;
  record_id?: number;
  values: {
    amount?: string;
    applied?: string;
    available?: string;
    method?: string;
    status?: string;
  };
  processed?: boolean;
}

/** One step of a scripted simulation (a wc:console Setting's config.steps). */
interface ConsoleStep {
  step: number;
  title: string;
  instruction: string;
  model?: string;
  action?: string;
  explanation?: string;
}

/** A simulation as its wc:console Setting describes it (apps/core/consoles.py seeds them;
 *  readme 100: a console is configuration, not code). */
interface SimulationDef {
  id: string;
  label: string;
  description: string;
  /** Does this simulation track an item? The WHICH is the user's one chosen
   *  item (simItemIda), not a per-simulation literal. Phase 1 sims are false. */
  needsItem: boolean;
  firstModel: string;    // first transaction model to open on right
  sequence: number;
  steps: ConsoleStep[];
}

const consoleToSim = (rec: any): SimulationDef => ({
  id: rec.ida, label: rec.name, description: rec.config?.description || rec.explanation || '',
  needsItem: !!rec.config?.needs_item, firstModel: rec.config?.first_model || '',
  sequence: Number(rec.config?.sequence) || 0, steps: Array.isArray(rec.config?.steps) ? rec.config.steps : [],
});

/** The simulator tracks one item at a time and the user picks it.
 *  There is deliberately NO default item. A literal here is a guess about
 *  someone else's data set — the previous one named a training item that no
 *  longer exists, so every panel sat empty with nothing saying why. */
/** Models whose header carries ship_via and finance (base_transaction_model). */
const TRANSACTION_HEADER_MODELS = new Set(["quote", "order", "invoice", "purchase", "workorder", "receipt"]);
/** Models whose status list has "planned" (select_lists). Contact, item and workorder do not;
 *  they start "active". A status off the model's list is refused (value_not_listed). */
const PLANNED_MODELS = new Set(["quote", "order", "invoice", "purchase", "receipt"]);
const SIM_ITEM_KEY = "wc:flightsim:item_ida";
const DEFAULT_SIM_ITEM_IDA = "";



interface SimDoc {
  model: string;
  record_id: number;
  ida: string;
}

/** A fresh run lists only its own documents. Resume replays the item's whole
 *  history, so keep the strip to the most recent few. */
const MAX_DOC_CHIPS = 6;

/** Documents that get a chip. The ida names the type (1023-inv), so the chip shows the ida. */
const DOC_MODELS = new Set(["quote", "order", "invoice", "purchase", "workorder", "receipt"]);

/** Refresh control for a panel section. All three panels come from one call,
 *  so each button refreshes the same data. */
const SectionRefresh: React.FC<{ onClick: () => void; loading: boolean }> = ({ onClick, loading }) => (
  <button className="fs-btn fs-section-refresh" onClick={onClick} disabled={loading} title="Refresh">
    <FaSync size={9} className={loading ? "animate-spin" : ""} />
  </button>
);

/* ------------------------------------------------------------------ */
/*  Column definitions for transaction array                           */
/* ------------------------------------------------------------------ */

const QUANTITY_FIELDS = ["on_hand", "on_qt", "on_so", "on_po", "on_wo", "available"] as const;

const QUANTITY_LABELS: Record<string, string> = {
  on_hand: "On Hand",
  on_qt: "On Prop",
  on_so: "On SO",
  on_po: "On PO",
  on_wo: "On WO",
  available: "Available",
};


/* ------------------------------------------------------------------ */
/*  Transform backend data → TransactionRow[]                          */
/* ------------------------------------------------------------------ */

function transformRows(data: any): TransactionRow[] {
  if (!data?.rows) return [];
  return data.rows.map((row: any, idx: number) => {
    let glSummary = "";
    if (row.gl && row.gl.length > 0) {
      glSummary = row.gl
        .map((e: any) => `${e.side === "debit" ? "DR" : "CR"} ${e.account.split("-").slice(-2, -1)[0]} ${formatCurrency(e.amount)}`)
        .join(", ");
    }
    return {
      id: `${row.type}-${idx}`,
      type: row.type,
      label: row.label,
      on_hand: row.values?.on_hand ?? "",
      on_qt: row.values?.on_qt ?? "",
      on_so: row.values?.on_so ?? "",
      on_po: row.values?.on_po ?? "",
      on_wo: row.values?.on_wo ?? "",
      available: row.values?.available ?? "",
      gl_summary: glSummary,
      model: row.model,
      record_id: row.record_id,
      processed: row.processed,
      hint: row.hint,
      ida: row.ida,
    } as TransactionRow;
  });
}

/* ------------------------------------------------------------------ */
/*  Main Component                                                     */
/* ------------------------------------------------------------------ */

/* ------------------------------------------------------------------ */
/*  Item picker — the simulator tracks ONE item and the user picks it   */
/* ------------------------------------------------------------------ */

const SimItemPicker: React.FC<{
  current: string;
  onPick: (ida: string) => void;
  onClose: () => void;
}> = ({ current, onPick, onClose }) => {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<any[]>([]);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (query.trim().length < 2) { setResults([]); return; }
    const t = setTimeout(async () => {
      setBusy(true);
      try {
        const { getRecords } = await import("../../api/wcapi");
        const res: any = await getRecords("item", { keyword: query.trim(), limit: 10 });
        setResults(res?.results || []);
      } catch { setResults([]); }
      finally { setBusy(false); }
    }, 250);
    return () => clearTimeout(t);
  }, [query]);

  return (
    <div className="fs-item-picker">
      <div className="fs-item-picker-head">
        <span>Simulation item — one at a time</span>
        <button className="fs-btn" onClick={onClose}>Close</button>
      </div>
      <input
        autoFocus
        className="fs-item-picker-input"
        placeholder="Search items by ida, sku, or name…"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
      />
      <div className="fs-item-picker-results">
        {busy && <div className="fs-item-picker-empty">Searching…</div>}
        {!busy && query.trim().length >= 2 && results.length === 0 && (
          <div className="fs-item-picker-empty">No items match “{query}”.</div>
        )}
        {results.map((r) => {
          return (
            <button
              key={r.id}
              className={`fs-item-picker-row${r.ida === current ? " is-current" : ""}`}
              onClick={() => { onPick(r.ida); onClose(); }}
            >
              {/* ida and sku are different fields and are routinely confused —
                  the simulator matches on ida, so show both. */}
              <span className="fs-item-picker-ida">{r.ida}</span>
              {r.sku && r.sku !== r.ida && (
                <span className="fs-item-picker-sku">sku {r.sku}</span>
              )}
              <span className="fs-item-picker-name">{r.name}</span>
            </button>
          );
        })}
      </div>
    </div>
  );
};

const FlightSimConsole: React.FC = () => {
  const location = useLocation();
  const navigate = useNavigate();

  // Active simulation
  const [activeSim, setActiveSim] = useState<SimulationDef | null>(null);

  // Split position
  const [splitWidth, setSplitWidth] = useState(640);
  const [dragging, setDragging] = useState(false);

  // Item being tracked
  const [itemId, setItemId] = useState<number | null>(null);
  const [itemIda, setItemIda] = useState("");
  const [itemName, setItemName] = useState("");

  // The simulator tracks exactly ONE item, and the user chooses which.
  // Every simulation that needs an item uses this one. The item is a real
  // record and is never reset: a simulation deletes nothing (Bill, 2026-11-11).
  const [simItemIda, setSimItemIda] = useState<string>(() => {
    try { return localStorage.getItem(SIM_ITEM_KEY) || DEFAULT_SIM_ITEM_IDA; }
    catch { return DEFAULT_SIM_ITEM_IDA; }
  });
  const [showItemPicker, setShowItemPicker] = useState(false);
  const [simError, setSimError] = useState<string | null>(null);

  const chooseSimItem = useCallback((ida: string) => {
    setSimItemIda(ida);
    try { localStorage.setItem(SIM_ITEM_KEY, ida); } catch { /* ignore */ }
  }, []);

  // Item quantities (opening state)
  const [itemQty, setItemQty] = useState<Record<string, number>>({});

  // vCard import dialog

  // Transaction array
  const [rows, setRows] = useState<TransactionRow[]>([]);
  const [cashRows, setCashRows] = useState<CashRow[]>([]);
  // Fresh start time (epoch ms, UTC). The panels show only what happens from
  // here on; null = full history (shift-click resume).
  const [simSince, setSimSince] = useState<number | null>(null);
  const [loading, setLoading] = useState(false);

  // Section heights (percentages of left panel)
  const [sectionHeights, setSectionHeights] = useState<[number, number, number]>([50, 25, 25]);
  const [vDragging, setVDragging] = useState<number | null>(null); // which handle (0 or 1)

  // Right panel
  const [rightModel, setRightModel] = useState<string | null>(null);
  // The simulations and their steps: the wc:console Settings, in sequence.
  const [sims, setSims] = useState<SimulationDef[]>([]);
  const [simsError, setSimsError] = useState<string | null>(null);
  // The short exercises, above the simulations. The server refuses one outside the demo data;
  // here the same answer only hides the list.
  const windowManager = useWindowManager();
  const [exercises, setExercises] = useState<Exercise[]>([]);
  const [isDemo, setIsDemo] = useState(false);
  const [running, setRunning] = useState<{ exercise: Exercise; started: Started } | null>(null);
  const [exerciseSaid, setExerciseSaid] = useState("");
  const [starting, setStarting] = useState(false);
  useEffect(() => { fetchBackendSystemInfo().then((info) => setIsDemo(info?.data_set.is_demo === true)); }, []);
  const runExercise = async (exercise: Exercise) => {
    setStarting(true);
    setExerciseSaid("");
    try { setRunning({ exercise, started: await startExercise(exercise.id) }); }
    catch (err) { setExerciseSaid(refusalMessage(err)); }
    finally { setStarting(false); }
  };
  const exerciseClosed = (made: NamedRecord, open: boolean) => {
    setRunning(null);
    setExerciseSaid(`Made ${made.model} ${made.ida}.`);
    if (open) windowManager.ensureWindow(getModelDetailPath(made.model, made.id), getModelWindowTitle(made.model, made.id, made.ida));
  };
  useEffect(() => {
    getRecords('setting', { purpose: 'wc:console', is_active: true, limit: 100 }).then((res: any) => {
      // Only the simulations: the defaults console is a wc:console too (kind 'defaults').
      const list = (res?.results || []).filter((rec: any) => (rec.config?.kind || 'sim') === 'sim').map(consoleToSim).sort((a: SimulationDef, b: SimulationDef) => a.sequence - b.sequence);
      setSims(list);
      setExercises((res?.results || []).filter((rec: any) => rec.config?.kind === 'exercise').map(settingToExercise)
        .sort((a: Exercise, b: Exercise) => a.sequence - b.sequence));
      if (!list.length) setSimsError('No consoles in this installation — a staff member runs: manage.py seed_consoles');
    }).catch((e: any) => setSimsError(`Could not read the consoles: ${e?.message || e}`));
  }, []);
  const [stepIndex, setStepIndex] = useState(0);
  const [rightRecordId, setRightRecordId] = useState<number>(0);

  const splitRef = useRef<HTMLDivElement>(null);
  const leftRef = useRef<HTMLDivElement>(null);
  const handleMouseDown = useCallback(() => setDragging(true), []);

  // Auto-start simulation from URL path (e.g., /flight-sim/inventory)
  const autoStarted = useRef(false);
  useEffect(() => {
    if (autoStarted.current) return;
    const pathParts = location.pathname.split('/');
    const simId = pathParts[pathParts.length - 1]; // last segment
    const sim = sims.find(s => s.id === simId);
    if (sim) {
      autoStarted.current = true;
      startSimulation(sim, false);
    }
  }, [location.pathname, sims]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!dragging) return;
    const onMove = (e: MouseEvent) => {
      const container = splitRef.current?.parentElement;
      if (!container) return;
      const rect = container.getBoundingClientRect();
      setSplitWidth(Math.max(300, Math.min(e.clientX - rect.left, rect.width - 300)));
    };
    const onUp = () => setDragging(false);
    document.addEventListener("mousemove", onMove);
    document.addEventListener("mouseup", onUp);
    return () => { document.removeEventListener("mousemove", onMove); document.removeEventListener("mouseup", onUp); };
  }, [dragging]);

  // Vertical section drag
  useEffect(() => {
    if (vDragging === null) return;
    const onMove = (e: MouseEvent) => {
      const container = leftRef.current;
      if (!container) return;
      const rect = container.getBoundingClientRect();
      const totalHeight = rect.height;
      if (totalHeight <= 0) return;
      const y = e.clientY - rect.top;
      const pct = (y / totalHeight) * 100;

      setSectionHeights(prev => {
        const next: [number, number, number] = [...prev];
        if (vDragging === 0) {
          // Dragging between counts and money
          const newTop = Math.max(15, Math.min(pct, 100 - next[2] - 15));
          next[1] = 100 - newTop - next[2];
          next[0] = newTop;
        } else {
          // Dragging between money and GL
          const topFixed = next[0];
          const remaining = 100 - topFixed;
          const midPct = Math.max(15, Math.min(pct - topFixed, remaining - 15));
          next[1] = midPct;
          next[2] = remaining - midPct;
        }
        return next;
      });
    };
    const onUp = () => setVDragging(null);
    document.addEventListener("mousemove", onMove);
    document.addEventListener("mouseup", onUp);
    return () => { document.removeEventListener("mousemove", onMove); document.removeEventListener("mouseup", onUp); };
  }, [vDragging]);

  /** Refresh transaction array */
  const refreshArray = useCallback(async () => {
    if (!itemId) return;
    setLoading(true);
    try {
      const res = await manageAction("get_flight_transactions", simSince ? { item_id: itemId, since: simSince } : { item_id: itemId });
      const data = res?.data?.data ?? res?.data ?? res;
      // A section that could not be built reports itself rather than rendering
      // as "no events yet", which is indistinguishable from "nothing happened".
      if (data?.error) setSimError(String(data.error));
      else if (data?.warnings?.length) setSimError(data.warnings.join(" · "));
      if (data && !data.error) {
        setRows(transformRows(data));
        setCashRows(data.cash_rows || []);
        if (data.item) {
          setItemIda(data.item.ida || "");
          setItemName(data.item.name || "");
          setItemQty(data.item.quantity || {});
        }
      }
    } catch (e) {
      console.error("Transaction array refresh failed:", e);
    } finally {
      setLoading(false);
    }
  }, [itemId, simSince]);

  useEffect(() => { if (itemId) refreshArray(); }, [itemId, refreshArray]);

  /** Create a blank transaction record.
   *  The simulator's tax jurisdiction (test_8%) and carrier (test_4%) override the
   *  customer's normal defaults, so every run gives the same numbers. A user may
   *  change them back; the outcome then changes (Bill, 2026-09-19). */
  const createSimRecord = async (model: string): Promise<number | null> => {
    try {
      // ship_via and finance are transaction-header columns. A contact or an
      // item has neither, and the backend refuses unknown fields.
      let header: Record<string, unknown> = {};
      if (TRANSACTION_HEADER_MODELS.has(model)) {
        const defaults = await manageAction("get_sim_header_defaults", {}) as any;
        const simHeader = defaults?.data ?? defaults ?? {};
        header = {
          ...(simHeader.ship_via ? { ship_via: simHeader.ship_via } : {}),
          ...(simHeader.finance ? { finance: simHeader.finance } : {}),
        };
      }
      const result = await createRecord(model, {
        status: PLANNED_MODELS.has(model) ? "planned" : "active",
        ...header,
        metadata: { flight_sim: true },
      }) as any;
      const newId = result?.id;
      if (!newId) setSimError(`Could not create the ${model} this simulation starts from.`);
      return newId || null;
    } catch (e) {
      // Say so on the screen. "Ready" with nothing behind it reads as "waiting
      // for you", not "the first record was refused".
      const msg = (e as Error)?.message ?? String(e);
      setSimError(`Could not create ${model}: ${msg.split(/[?.](?=: )/)[0]}`);
      return null;
    }
  };

  /** Start a simulation.
   *  Click = a new record on the chosen item; nothing is reset or deleted.
   *  Shift-click = resume last (find most recent from transaction data).
   */
  // itemIda: pass the ida just picked. setSimItemIda has not re-rendered yet,
  // so reading simItemIda here would look up the PREVIOUS item and report
  // the new one "not found".
  const startSimulation = async (sim: SimulationDef, resume = false, itemIda?: string) => {
    setActiveSim(sim);
    setStepIndex(0);
    setLoading(true);
    // Small margin so browser/server clock skew cannot hide the first new line.
    setSimSince(resume ? null : Date.now() - 5000);
    setRows([]);
    setCashRows([]);
    // Phase 1 sims have no item — narrow the left panel to give the form more room
    if (!sim.needsItem) {
      setSplitWidth(280);
    }
    setSimError(null);
    try {
      // Company profile sim — find the Setting by ida and open it
      if (sim.id === 'company-profile') {
        const { getRecords } = await import('../../api/wcapi');
        const res = await getRecords('setting', { ida: 'company-profile', limit: 1 }) as any;
        const rec = (res?.results || [])[0];
        if (rec?.id) {
          setRightModel('setting');
          setRightRecordId(rec.id);
          setRows([
            { id: 'company', type: 'item' as const, label: 'Company Name & Address', on_hand: rec.config?.company?.name ? '✓' : '—', on_qt: '', on_so: '', on_po: '', on_wo: '', available: '', gl_summary: 'config.company' },
            { id: 'ship_to', type: 'item' as const, label: 'Ship-To Address', on_hand: rec.config?.company?.address_ship_to?.street1 ? '✓' : '—', on_qt: '', on_so: '', on_po: '', on_wo: '', available: '', gl_summary: 'config.company.address_ship_to' },
            { id: 'logos', type: 'item' as const, label: 'Logos', on_hand: rec.config?.logos?.primary ? '✓' : '—', on_qt: '', on_so: '', on_po: '', on_wo: '', available: '', gl_summary: 'config.logos' },
            { id: 'documents', type: 'item' as const, label: 'Document Templates', on_hand: rec.config?.documents?.invoice_template ? '✓' : '—', on_qt: '', on_so: '', on_po: '', on_wo: '', available: '', gl_summary: 'config.documents' },
            { id: 'print', type: 'item' as const, label: 'Print Defaults', on_hand: rec.config?.print_defaults?.paper_size ? '✓' : '—', on_qt: '', on_so: '', on_po: '', on_wo: '', available: '', gl_summary: 'config.print_defaults' },
            { id: 'receivables', type: 'item' as const, label: 'Receivables & Statements', on_hand: rec.config?.receivables?.finance_charge_pct !== undefined ? '✓' : '—', on_qt: '', on_so: '', on_po: '', on_wo: '', available: '', gl_summary: 'config.receivables' },
            { id: 'accounting', type: 'item' as const, label: 'Accounting Integration', on_hand: rec.config?.accounting?.package ? '✓' : '—', on_qt: '', on_so: '', on_po: '', on_wo: '', available: '', gl_summary: 'config.accounting' },
          ]);
        }
        setLoading(false);
        return;
      }

      // Phase 1 sims may not have an item — skip reset and item lookup
      let loadedItemId: number | null = null;

      if (sim.needsItem) {
        const ida = (itemIda ?? simItemIda).trim();

        // No item chosen yet — ask, rather than calling the backend with an
        // empty ida and landing back on an empty panel with no explanation.
        if (!ida) {
          setItemId(null);
          setSimError("Flight simulator limits you to one item");
          setShowItemPicker(true);
          setLoading(false);
          return;
        }

        const res = await manageAction("get_item_by_ida", { ida });
        const data = res?.data?.data ?? res?.data ?? res;
        if (data?.item?.id) {
          loadedItemId = data.item.id;
          setItemId(loadedItemId);
          setItemIda(data.item.ida || ida);
          setItemName(data.item.name || "");
          setItemQty(data.item.quantity || {});
        } else {
          // Say so. Without this the panels sit on "No count events yet",
          // which reads as "you have not done anything" rather than
          // "the item this simulation watches does not exist".
          setItemId(null);
          setItemIda(ida);
          setItemName("");
          setItemQty({});
          setSimError("Flight simulator limits you to one item");
          setShowItemPicker(true);
        }
      }

      let recordId: number | null = null;

      // Shift-click: find most recent existing record
      if (resume && loadedItemId) {
        const txRes = await manageAction("get_flight_transactions", { item_id: loadedItemId });
        const txData = txRes?.data?.data ?? txRes?.data ?? txRes;
        if (txData && !txData.error) {
          setRows(transformRows(txData));
          const txRows = txData.rows || [];
          for (let i = txRows.length - 1; i >= 0; i--) {
            const row = txRows[i];
            if (row.model === sim.firstModel && row.record_id) {
              recordId = row.record_id;
              break;
            }
          }
        }
      }

      // Click (or no existing found): always create fresh
      if (!recordId) {
        setRows([]);
        recordId = await createSimRecord(sim.firstModel);
      }

      if (recordId) {
        setRightModel(sim.firstModel);
        setRightRecordId(recordId);
      }
    } catch (e) {
      setSimError(`Start failed: ${(e as Error)?.message ?? String(e)}`);
    } finally {
      setLoading(false);
    }
  };

  const handleRowSelect = (row: TransactionRow) => {
    // The right panel is a transaction form; a pending record opens only by double-click.
    if (row.model && row.record_id && row.model !== "pending") {
      setRightModel(row.model);
      setRightRecordId(row.record_id);
    }
  };

  /** Documents in this simulation, in the order they were added: every parent
   *  document with a line in the Counts panel, plus the record open on the right
   *  (a new header has no line yet). Reopen one to add more records to it. */
  const simDocs: SimDoc[] = [];
  for (const row of rows) {
    if (!row.type.endsWith("_line") || !row.model || !row.record_id) continue;
    if (simDocs.some((d) => d.model === row.model && d.record_id === row.record_id)) continue;
    simDocs.push({ model: row.model, record_id: row.record_id, ida: row.ida || `#${row.record_id}` });
  }
  if (rightModel && rightRecordId && DOC_MODELS.has(rightModel)
      && !simDocs.some((d) => d.model === rightModel && d.record_id === rightRecordId)) {
    simDocs.push({ model: rightModel, record_id: rightRecordId, ida: `#${rightRecordId}` });
  }

  /** What the Journal Entries panel posts: the invoices, their cash, the receipts. */
  const journalDocs: JournalDoc[] = [
    ...simDocs.filter((d) => d.model === "invoice")
      .map((d) => ({ model: "invoice" as const, id: d.record_id, ida: d.ida })),
    ...cashRows.filter((c) => c.type === "cash" && c.record_id)
      .map((c) => ({ model: "cash" as const, id: c.record_id as number, ida: c.label.replace(/^Cash\s*#?/, "") })),
    ...simDocs.filter((d) => d.model === "receipt")
      .map((d) => ({ model: "receipt" as const, id: d.record_id, ida: d.ida })),
  ];

  /** Double-click: open the transaction or pending record on its own, so the
   *  trainee can see the two are separate records. */
  const openRowRecord = (row: TransactionRow) => {
    if (row.model && row.record_id) window.open(`/${row.model}/${row.record_id}`, "_blank");
  };

  /* ---------------------------------------------------------------- */
  /*  Simulation Select List (initial state)                           */
  /* ---------------------------------------------------------------- */

  /** Audit mode — enter an invoice number, load its full picture */
  const startAudit = async (invoiceIda: string) => {
    if (!invoiceIda.trim()) return;
    setLoading(true);
    // The audit loads the invoice's item, so its panels show (counts, money, journal entries).
    setActiveSim({ id: "audit", label: `Audit: Invoice ${invoiceIda}`, description: "Transaction audit view", needsItem: true, firstModel: "invoice", sequence: 0, steps: [] });
    try {
      const res = await manageAction("get_flight_by_invoice", { invoice_ida: invoiceIda.trim() });
      const data = res?.data?.data ?? res?.data ?? res;
      if (data?.error) {
        setActiveSim(null);
        alert(data.error);
        return;
      }
      setRows(transformRows(data));
      setCashRows(data.cash_rows || []);
      if (data.item) {
        setItemId(data.item.id);
        setItemIda(data.item.ida || "");
        setItemName(data.item.name || "");
        setItemQty(data.item.quantity || {});
      }
      if (data.invoice) {
        setRightModel("invoice");
        setRightRecordId(data.invoice.id);
      }
    } catch (e) {
      console.error("Audit load failed:", e);
      setActiveSim(null);
    } finally {
      setLoading(false);
    }
  };

  if (running) return <ExerciseRunner exercise={running.exercise} started={running.started} onClosed={exerciseClosed} />;

  if (!activeSim) {
    return (
      <div className="fs-select-root">
        <div className="fs-select-header">
          <h2 className="fs-select-title">Flight Simulator</h2>
          {isDemo && exercises.length > 0 && (
            <section className="fs-exercises" data-wc="exercises" aria-label="Exercises">
              <p className="fs-select-desc">Pick the one you have a question on. Each is short and stands alone: the program does it on a new record, which you can open at the end to see where it leads.</p>
              <div className="fs-select-grid">
                {exercises.map((e) => (
                  <button key={e.ida} type="button" className="fs-sim-card" disabled={starting} data-wc={`exercise-${e.ida}`} onClick={() => runExercise(e)}>
                    <span className="fs-sim-label">{e.label}</span>
                    <span className="fs-sim-desc">{e.description}</span>
                  </button>
                ))}
              </div>
              {exerciseSaid && <p role="status" className="fs-exercise-said" data-wc="exercise-said">{exerciseSaid}</p>}
            </section>
          )}
          <p className="fs-select-desc">
            Choose a simulation to learn how transactions flow through WebClerk.
            Each simulation uses the item you choose and walks you through creating
            real transactions while watching quantities, pending records, and GL accounts change.
          </p>
        </div>

        {/* Audit mode — enter an invoice number */}
        <div className="fs-audit-bar">
          <span className="fs-audit-label">Audit</span>
          <input
            className="fs-audit-input"
            placeholder="Invoice # (e.g. 1023 or 1023-inv)"
            onKeyDown={(e) => {
              if (e.key === "Enter") startAudit((e.target as HTMLInputElement).value);
            }}
          />
          <button
            className="fs-btn"
            onClick={() => {
              const input = document.querySelector('.fs-audit-input') as HTMLInputElement;
              if (input) startAudit(input.value);
            }}
          >
            Look Up
          </button>
        </div>

        {simsError && <div className="fs-error">{simsError}</div>}
        <div className="fs-select-grid">
          {sims.map((sim) => (
            <button
              key={sim.id}
              className="fs-sim-card"
              onClick={(e) => {
                if (sim.id === 'admin-tools') {
                  navigate('/admin-tools');
                  return;
                }
                startSimulation(sim, e.shiftKey);
              }}
            >
              <span className="fs-sim-label">{sim.label}</span>
              <span className="fs-sim-desc">{sim.description}</span>
            </button>
          ))}
        </div>
      </div>
    );
  }

  /* ---------------------------------------------------------------- */
  /*  Active Simulation (db.list + db.form)                            */
  /* ---------------------------------------------------------------- */

  return (
    <div className="fs-root db-root" data-theme="dark">
      {/* Sim info bar */}
      <div className="fs-sim-bar">
        <button className="fs-btn" onClick={() => { setActiveSim(null); setItemId(null); setRows([]); setRightModel(null); }}>
          &larr; Simulations
        </button>
        <span className="fs-sim-bar-title">{activeSim.label}</span>
        {itemId && (
          <span className="fs-header-meta">
            {itemIda} &mdash; {itemName} &mdash; {rows.length} rows
          </span>
        )}
        <button className="fs-btn" onClick={refreshArray} disabled={loading}>
          <FaSync size={10} className={loading ? "animate-spin" : ""} /> Refresh
        </button>
        {activeSim?.needsItem && (
          <button
            className={`fs-btn${!itemId ? " fs-btn-unresolved" : ""}`}
            onClick={() => setShowItemPicker(true)}
            title={itemId
              ? "The simulator tracks one item. Click to choose which."
              : "This item was not found — the panels stay empty until one is chosen."}
          >
            Item: {simItemIda || "choose…"}
            {!itemId && simItemIda && <span className="fs-watch-badge is-missing">not found</span>}
          </button>
        )}
        {simDocs.length > 0 && (
          <div className="fs-doc-strip">
            <span className="fs-doc-strip-label">Documents</span>
            {simDocs.slice(-MAX_DOC_CHIPS).map((d) => {
              const active = d.model === rightModel && d.record_id === rightRecordId;
              return (
                <button
                  key={`${d.model}-${d.record_id}`}
                  className={`fs-btn fs-doc-chip${active ? " is-active" : ""}`}
                  onClick={() => { setRightModel(d.model); setRightRecordId(d.record_id); }}
                  onDoubleClick={() => window.open(`/${d.model}/${d.record_id}`, "_blank")}
                  title={`Open ${d.model} ${d.ida} here to add more records · double-click for a new window`}
                >
                  {d.ida}
                </button>
              );
            })}
          </div>
        )}
      </div>

      {/* The simulation's steps (its wc:console Setting): what to do, then why — in a floating
          panel the person drags, hides and shows, so the forms get the height (Bill, 2026-11-08). */}
      <FloatingSteps steps={activeSim.steps} index={stepIndex} onIndex={setStepIndex} />

      {showItemPicker && (
        <SimItemPicker
          current={simItemIda}
          onPick={(ida) => { chooseSimItem(ida); if (activeSim) startSimulation(activeSim, false, ida); }}
          onClose={() => setShowItemPicker(false)}
        />
      )}

      {simError && (
        <div className="fs-sim-error" role="alert">
          {simError}
          <button className="fs-btn" onClick={() => setSimError(null)}>Dismiss</button>
        </div>
      )}

      {/* Main content — left/right split */}
      <div className={`fs-split ${dragging ? "fs-split--dragging" : ""}`}>
        {/* Left panel — Item summary + Transaction Array (hidden for Phase 1 sims with no item) */}
        {activeSim?.needsItem && (<>
        <div className="fs-left" ref={leftRef} style={{ width: splitWidth }}>
          {/* Item opening quantities */}
          {itemId && (
            <div className="fs-item-summary">
              <div className="fs-item-header">
                <span className="fs-item-ida">{itemIda}</span>
                <span className="fs-item-name">{itemName}</span>
              </div>
              <div className="fs-item-quantities">
                {QUANTITY_FIELDS.map((field) => (
                  <div key={field} className="fs-item-qty-cell">
                    <span className="fs-item-qty-label">{QUANTITY_LABELS[field]}</span>
                    <span className="fs-item-qty-value">{itemQty[field] ?? 0}</span>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Three vertically-stacked sections with drag handles */}
          <div className={`fs-left-sections ${vDragging !== null ? "fs-split--dragging" : ""}`}>
            {/* Section 1: Counts */}
            <div className="fs-section" style={{ height: `${sectionHeights[0]}%` }}>
              <div className="fs-section-header">
                Counts <span>{rows.length} rows</span>
              </div>
              <div className="fs-section-content">
                {rows.length > 0 ? (
                  <div className="fs-transaction-table">
                    <div className="fs-tx-header">
                      <span className="fs-tx-cell fs-tx-event">Event</span>
                      {QUANTITY_FIELDS.map((f) => (
                        <span key={f} className="fs-tx-cell fs-tx-qty">{QUANTITY_LABELS[f]}</span>
                      ))}
                      <span className="fs-tx-cell fs-tx-gl">GL Impact</span>
                    </div>
                    {rows.map((row) => {
                      const isItem = row.type === "item";
                      const isPending = row.type === "pending";
                      const isLine = row.type.endsWith("_line");
                      const rowClass = isItem ? "fs-tx-row--item"
                        : isPending && row.processed ? "fs-tx-row--pending-applied"
                        : isPending ? "fs-tx-row--pending-unapplied"
                        : "fs-tx-row--line";
                      return (
                        <div
                          key={row.id}
                          className={`fs-tx-row ${rowClass}`}
                          onClick={() => handleRowSelect(row)}
                          onDoubleClick={() => openRowRecord(row)}
                          title={row.model && row.record_id ? `${row.hint ? row.hint + "\n" : ""}Double-click to open ${row.model} ${row.record_id} in a new window` : undefined}
                        >
                          <span className="fs-tx-cell fs-tx-event">
                            {isItem ? "■ " : isPending ? "● " : isLine ? "▶ " : ""}
                            {row.label}
                          </span>
                          {QUANTITY_FIELDS.map((f) => {
                            const val = row[f];
                            if (val === undefined || val === null || val === "" || val === 0) {
                              return <span key={f} className="fs-tx-cell fs-tx-qty fs-tx-empty">—</span>;
                            }
                            const s = String(val);
                            const cls = s.startsWith("+") ? "fs-qty-positive"
                              : s.startsWith("-") ? "fs-qty-negative"
                              : "fs-qty-static";
                            return <span key={f} className={`fs-tx-cell fs-tx-qty ${cls}`}>{s}</span>;
                          })}
                          <span className="fs-tx-cell fs-tx-gl">
                            {row.gl_summary || "—"}
                          </span>
                        </div>
                      );
                    })}
                  </div>
                ) : (
                  <div className="fs-section-empty">
                    {loading ? "Loading..." : "No count events yet"}
                  </div>
                )}
              </div>
            </div>

            {/* Drag handle 1 */}
            <div
              className={`fs-vhandle ${vDragging === 0 ? "fs-vhandle--active" : ""}`}
              onMouseDown={() => setVDragging(0)}
            />

            {/* Section 2: Money */}
            <div className="fs-section" style={{ height: `${sectionHeights[1]}%` }}>
              <div className="fs-section-header">
                Money
                <span className="fs-section-header-tools">
                  {cashRows.length} rows
                  <SectionRefresh onClick={refreshArray} loading={loading} />
                </span>
              </div>
              <div className="fs-section-content">
                {cashRows.length > 0 ? (
                  <div className="fs-pay-table">
                    <div className="fs-pay-header">
                      <span className="fs-pay-cell fs-pay-label">Cash</span>
                      <span className="fs-pay-cell fs-pay-amount">Amount</span>
                      <span className="fs-pay-cell fs-pay-amount">Applied</span>
                      <span className="fs-pay-cell fs-pay-amount">Available</span>
                      <span className="fs-pay-cell fs-pay-status">Status</span>
                    </div>
                    {cashRows.map((row, idx) => {
                      const isApp = row.type === "cash-application";
                      return (
                        <div
                          key={`pay-${idx}`}
                          className={`fs-pay-row ${isApp ? "fs-pay-row--application" : "fs-pay-row--cash"}`}
                          onClick={() => {
                            if (row.model && row.record_id) {
                              setRightModel(row.model);
                              setRightRecordId(row.record_id);
                            }
                          }}
                        >
                          <span className="fs-pay-cell fs-pay-label">{row.label}</span>
                          <span className="fs-pay-cell fs-pay-amount">{row.values.amount || "—"}</span>
                          <span className="fs-pay-cell fs-pay-amount">{row.values.applied || "—"}</span>
                          <span className="fs-pay-cell fs-pay-amount">{row.values.available || "—"}</span>
                          <span className="fs-pay-cell fs-pay-status">{row.values.status || "—"}</span>
                        </div>
                      );
                    })}
                  </div>
                ) : (
                  <div className="fs-section-empty">No money events yet</div>
                )}
              </div>
            </div>

            {/* Drag handle 2 */}
            <div
              className={`fs-vhandle ${vDragging === 1 ? "fs-vhandle--active" : ""}`}
              onMouseDown={() => setVDragging(1)}
            />

            {/* Section 3: Journal Entries — what each document posts, previewed then posted */}
            <div className="fs-section" style={{ height: `${sectionHeights[2]}%` }}>
              <div className="fs-section-header">
                Journal Entries
                <span className="fs-section-header-tools">
                  {journalDocs.length} documents
                  <SectionRefresh onClick={refreshArray} loading={loading} />
                </span>
              </div>
              <div className="fs-section-content">
                <JournalEntriesPanel key={journalDocs.map((d) => `${d.model}:${d.id}`).join(",")}
                                     docs={journalDocs} onPosted={refreshArray} />
              </div>
            </div>
          </div>
        </div>

        {/* Drag handle */}
        <div
          ref={splitRef}
          className={`fs-handle ${dragging ? "fs-handle--active" : ""}`}
          onMouseDown={handleMouseDown}
        />
        </>)}

        {/* Right panel — Transaction Form */}
        <div className="fs-right">
          {rightModel ? (
            <Suspense fallback={<div className="fs-empty">Loading {rightModel}...</div>}>
              <DbForm
                modelName={rightModel}
                recordId={rightRecordId}
                onNavigate={(model: string, id: number) => { setRightModel(model); setRightRecordId(id); refreshArray(); }}
                onAfterSave={() => refreshArray()}
                // The form opens what a workflow converts to (saved with its lines) and
                // tells us through onNavigate; here we only refresh the quantities.
                onWorkflowComplete={() => refreshArray()}
              />
            </Suspense>
          ) : (
            <div className="fs-empty">
              <div className="fs-empty-box">
                <p className="fs-empty-title">Ready</p>
                <p className="fs-empty-desc">{activeSim.description}</p>
              </div>
            </div>
          )}
        </div>
      </div>

    </div>
  );
};

export default FlightSimConsole;
