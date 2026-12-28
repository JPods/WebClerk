/* LastChecked: 2026-06-30 | WhereUsed: /transactions/apply-cash | WhoCreated: Claude */
/**
 * ApplyCash — Full cash application workflow.
 *
 * Two-pane layout:
 *   Left:  Unapplied cash: received, or paid out to a customer. Click one to select.
 *   Right: Open invoices for that cash's customer; for cash paid out, their credit memos, whose
 *          amounts are negative (Bill, 2026-12-20). Per-invoice apply amount.
 *
 * Workflow: Select cash -> see invoices -> enter amounts (or Auto Apply) ->
 *           review summary -> Submit -> invoice~apply_balance on each invoice, which writes
 *           its Pending application record.
 */
import React, { useState, useEffect, useCallback, useMemo } from 'react';
import { useDispatch } from 'react-redux';
import { useAppSelector } from '@/store/hooks';
import { isAccountingLogin } from '@/utils/adminLogin';
import {
  FaSearch,
  FaCheck,
  FaSync,
  FaSpinner,
  FaEraser,
  FaMagic,
} from 'react-icons/fa';
import PageBreadcrumb from '@/components/common/PageBreadCrumb';
import { formatDt } from '@/utils/fieldFormatters';
import ComponentCard from '@/components/common/ComponentCard';
import { everyRecord } from '@/api/everyRecord';
import { showToast } from '@/store/slices/toastSlice';
import useCashApplication, {
  CashRecord,
  InvoiceRecord,
} from '../hooks/useCashApplication';
import { formatCurrency } from '@/utils/stringUtils';
import { DbColumns, type DbColumnDef } from '@/apps/common/components/panels/DbColumns';

/* ------------------------------------------------------------------ */
/*  Types                                                              */
/* ------------------------------------------------------------------ */


/* ------------------------------------------------------------------ */
/*  Helpers                                                            */
/* ------------------------------------------------------------------ */


const formatDate = (dateStr?: string | null): string => {
  if (!dateStr) return '--';
  return formatDt(dateStr, 'date');
};

/** Return CSS classes for invoice aging color bands. */
const agingColor = (days: number): string => {
  if (days >= 90)
    return 'bg-red-100 text-red-700 dark:bg-red-900/30 dark:text-red-400';
  if (days >= 60)
    return 'bg-orange-100 text-orange-700 dark:bg-orange-900/30 dark:text-orange-400';
  if (days >= 30)
    return 'bg-yellow-100 text-yellow-700 dark:bg-yellow-900/30 dark:text-yellow-400';
  return 'bg-green-100 text-green-700 dark:bg-green-900/30 dark:text-green-400';
};

/* ------------------------------------------------------------------ */
/*  Component                                                          */
/* ------------------------------------------------------------------ */

/** The page applies through apply_cash_to_invoice, which the server gives accounting and admin. */
const ApplyCash: React.FC = () => {
  const mayApply = useAppSelector((state) => isAccountingLogin(state.auth.user));
  return mayApply ? <ApplyCashPanes /> : (
    <div data-wc="apply-cash" className="p-4 space-y-4">
      <PageBreadcrumb pageTitle="Apply Cash" />
      <p>Cash is applied here by accounting and admin. Ask someone who has one of those roles.</p>
    </div>
  );
};

const ApplyCashPanes: React.FC = () => {
  const dispatch = useDispatch();
  const {
    getUnpaidInvoices,
    applyCashToInvoice,
    calculateDaysPastDue,
    getInvoiceBalance,
    getCashAvailable,
  } = useCashApplication();

  /* ---------- cashEntries state ---------- */
  const [cashEntries, setCashEntries] = useState<CashRecord[]>([]);
  const [loadingCashEntries, setLoadingCashEntries] = useState(false);
  const [selectedCash, setSelectedCash] = useState<CashRecord | null>(null);
  const customerName = (c: CashRecord) => c.company?.name || (c.customer ? `Customer #${c.customer}` : '--');

  /* ---------- cash filters ---------- */
  const [cashSearch, setCashSearch] = useState('');
  const [filterDateFrom, setFilterDateFrom] = useState('');
  const [filterDateTo, setFilterDateTo] = useState('');

  /* ---------- invoices state ---------- */
  const [invoices, setInvoices] = useState<InvoiceRecord[]>([]);
  const [loadingInvoices, setLoadingInvoices] = useState(false);

  /* ---------- application amounts ---------- */
  const [applications, setApplications] = useState<Map<number, number>>(new Map());

  /* ---------- submit state ---------- */
  const [submitting, setSubmitting] = useState(false);

  // ?cash=<id> from the cash record's Apply Cash button, read once at mount
  const askedCash = React.useRef<string | null>(new URLSearchParams(window.location.search).get('cash'));
  const handleSelectCashRef = React.useRef<((cash: CashRecord) => void) | null>(null);

  /* ---------------------------------------------------------------- */
  /*  Load all unapplied cash                                      */
  /* ---------------------------------------------------------------- */

  const loadCashEntries = useCallback(async () => {
    setLoadingCashEntries(true);
    try {
      const params: Record<string, unknown> = {
        status: 'complete',
        exclude__available: 0,
        ordering: '-dt_created,-id',
      };
      if (filterDateFrom) params.dt_created__gte = filterDateFrom;
      if (filterDateTo) params.dt_created__lte = filterDateTo;

      const records: CashRecord[] = await everyRecord('cash', params);

      // Money in (and its adjustments: a discount, a write-off), or out to a customer, with some left
      const unapplied = records.filter((p) => p.available > 0.005 && (p.type === 'cash-in' || !!p.customer));
      setCashEntries(unapplied);
      // Opened from a cash record (?cash=<id>): that cash, selected
      const asked = Number(askedCash.current);
      const mine = asked ? unapplied.find((p) => p.id === asked) : undefined;
      if (mine) { askedCash.current = null; handleSelectCashRef.current?.(mine); }
    } catch (err) {
      console.error('Failed to load cash:', err);
      dispatch(showToast({ message: 'Failed to load cash', type: 'error' }));
    } finally {
      setLoadingCashEntries(false);
    }
  }, [filterDateFrom, filterDateTo, dispatch]);

  // Initial load
  useEffect(() => {
    loadCashEntries();
  }, [loadCashEntries]);

  /* ---------------------------------------------------------------- */
  /*  Filter cash client-side by search text                       */
  /* ---------------------------------------------------------------- */

  const filteredCashEntries = useMemo(() => {
    if (!cashSearch.trim()) return cashEntries;
    const q = cashSearch.toLowerCase();
    return cashEntries.filter((p) => {
      const ref = (p.reference_number || p.ida || `PAY-${p.id}`).toLowerCase();
      const org = customerName(p).toLowerCase();
      return ref.includes(q) || org.includes(q) || String(p.id).includes(q);
    });
  }, [cashEntries, cashSearch]);

  /* ---------------------------------------------------------------- */
  /*  When a cash entry is selected, load invoices for its customer       */
  /* ---------------------------------------------------------------- */

  const loadInvoicesForCash = useCallback(
    async (cash: CashRecord) => {
      const orgId = cash.customer;
      if (!orgId) {
        setInvoices([]);
        dispatch(
          showToast({ message: 'Cash has no linked customer', type: 'warning' }),
        );
        return;
      }
      setLoadingInvoices(true);
      try {
        const inv = await getUnpaidInvoices(String(orgId), cash.type === 'cash-out');
        setInvoices(inv);
      } finally {
        setLoadingInvoices(false);
      }
    },
    [getUnpaidInvoices, dispatch],
  );

  const handleSelectCash = useCallback(
    (cash: CashRecord) => {
      setSelectedCash(cash);
      setApplications(new Map());
      loadInvoicesForCash(cash);
    },
    [loadInvoicesForCash],
  );
  handleSelectCashRef.current = handleSelectCash;

  /* ---------------------------------------------------------------- */
  /*  Application amount helpers                                       */
  /* ---------------------------------------------------------------- */

  const setApplyAmount = useCallback((invoiceId: number, amount: number) => {
    setApplications((prev) => {
      const next = new Map(prev);
      if (!amount) {
        next.delete(invoiceId);
      } else {
        next.set(invoiceId, amount);
      }
      return next;
    });
  }, []);

  const totalApplied = useMemo(() => {
    let sum = 0;
    applications.forEach((amt) => {
      sum += amt;
    });
    return sum;
  }, [applications]);

  const cashAvailable = selectedCash
    ? getCashAvailable(selectedCash)
    : 0;

  const remaining = cashAvailable - totalApplied;
  /** Cash paid out clears credit memos: every amount applied is negative, as the memo is. */
  const sign = cashAvailable < 0 ? -1 : 1;
  const overApplied = remaining * sign < -0.005;

  /* ---------------------------------------------------------------- */
  /*  Auto Apply — FIFO oldest first                                   */
  /* ---------------------------------------------------------------- */

  const handleAutoApply = useCallback(() => {
    if (!selectedCash) return;

    const sorted = [...invoices].sort(
      (a, b) =>
        new Date(a.dt || a.dt_created || 0).getTime() -
        new Date(b.dt || b.dt_created || 0).getTime(),
    );

    let budget = cashAvailable * sign;
    const next = new Map<number, number>();

    for (const inv of sorted) {
      if (budget <= 0.005) break;
      const balance = getInvoiceBalance(inv) * sign;
      const toApply = Math.min(budget, balance);
      if (toApply > 0.005) {
        next.set(inv.id, parseFloat((toApply * sign).toFixed(2)));
        budget -= toApply;
      }
    }

    setApplications(next);
  }, [selectedCash, invoices, cashAvailable, sign, getInvoiceBalance]);

  const handleClearAmounts = useCallback(() => {
    setApplications(new Map());
  }, []);

  /* ---------------------------------------------------------------- */
  /*  Submit — create a Pending application for each line            */
  /* ---------------------------------------------------------------- */

  const handleSubmit = useCallback(async () => {
    if (!selectedCash || applications.size === 0) return;

    // Validate total does not exceed available
    if (overApplied) {
      dispatch(
        showToast({
          message: `Applied total (${formatCurrency(totalApplied)}) exceeds available (${formatCurrency(cashAvailable)})`,
          type: 'error',
        }),
      );
      return;
    }

    setSubmitting(true);
    let successCount = 0;
    let failCount = 0;

    try {
      // Apply each invoice sequentially (backend locks rows)
      for (const [invoiceId, amount] of applications.entries()) {
        if (!amount) continue;
        const result = await applyCashToInvoice(invoiceId, selectedCash.id, amount);
        if (result.success) {
          successCount++;
        } else {
          failCount++;
        }
      }

      if (successCount > 0) {
        dispatch(
          showToast({
            message: `Applied cash to ${successCount} invoice(s)${failCount > 0 ? ` (${failCount} failed)` : ''}`,
            type: failCount > 0 ? 'warning' : 'success',
          }),
        );
      } else if (failCount > 0) {
        dispatch(
          showToast({ message: `All ${failCount} applications failed`, type: 'error' }),
        );
      }

      // Refresh both panes
      setApplications(new Map());
      await loadCashEntries();

      // If cash still exists and still has balance, reload invoices
      // cashEntries will be stale; re-select will reload
      setSelectedCash(null);
      setInvoices([]);
    } finally {
      setSubmitting(false);
    }
  }, [
    selectedCash,
    applications,
    totalApplied,
    overApplied,
    cashAvailable,
    applyCashToInvoice,
    dispatch,
    loadCashEntries,
    cashEntries,
  ]);

  /* ---------------------------------------------------------------- */
  /*  Customer name for selected cash                               */
  /* ---------------------------------------------------------------- */

  const selectedCustomerName = useMemo(() => {
    if (!selectedCash) return '';
    return (
      customerName(selectedCash)
    );
  }, [selectedCash]);

  /* ---------------------------------------------------------------- */
  /*  Render                                                           */
  /* ---------------------------------------------------------------- */

  // Payments and invoices: the shared list (DbColumns).
  const cashColumns: DbColumnDef<any>[] = [
    { key: 'reference', label: 'Reference', render: (c) => <span className="font-mono">{c.reference_number || c.ida || `PAY-${c.id}`}</span> },
    { key: 'customer', label: 'Customer', render: (c) => customerName(c) },
    { key: 'available', label: 'Available', align: 'right', width: 90,
      render: (c) => <span className="font-mono" style={{ color: 'var(--db-accent-green)' }}>{formatCurrency(c.available)}</span> },
    { key: 'amount', label: 'Original', align: 'right', width: 90, render: (c) => <span className="font-mono">{formatCurrency(c.amount)}</span> },
    { key: 'dt_cash', label: 'Date', width: 90, render: (c) => formatDate(c.dt_cash || c.dt_created) },
    { key: 'method', label: 'Method', width: 90, render: (c) => (c.method || '').replace('-', ' ') || '--' },
  ];

  const invoiceColumns: DbColumnDef<any>[] = [
    { key: 'ida', label: 'Invoice', render: (inv) => <span className="font-mono">{inv.ida || inv.invoice_no || `#${inv.id}`}</span> },
    { key: 'dt', label: 'Date', width: 90, render: (inv) => formatDate(inv.dt || inv.dt_created) },
    { key: 'total', label: 'Total', align: 'right', width: 90, render: (inv) => <span className="font-mono">{formatCurrency(inv.totals?.total)}</span> },
    { key: 'balance', label: 'Balance', align: 'right', width: 90,
      render: (inv) => <span className="font-mono" style={{ color: 'var(--db-accent-gold, #d97706)' }}>{formatCurrency(getInvoiceBalance(inv))}</span> },
    { key: 'age', label: 'Age', align: 'center', width: 50, render: (inv) => {
        const days = calculateDaysPastDue(inv);
        return <span className={`inline-block min-w-[28px] px-1 rounded text-xs font-medium ${agingColor(days)}`}>{days}</span>;
      } },
    { key: 'apply', label: 'Apply', align: 'right', width: 100, render: (inv) => {
        const balance = getInvoiceBalance(inv);
        const current = applications.get(inv.id) ?? 0;
        return (
          <input data-wc="apply-cash-amount" type="number" step="0.01" min={Math.min(0, balance)} max={Math.max(0, balance)}
            value={current || ''} placeholder="0.00" className="db-input font-mono"
            style={{ width: 84, textAlign: 'right' }} onClick={(e) => e.stopPropagation()}
            onChange={(e) => {
              const val = parseFloat(e.target.value);
              // Capped at the invoice's balance, and in its sign however it was typed
              setApplyAmount(inv.id, isNaN(val) ? 0 : parseFloat((sign * Math.min(Math.abs(val), Math.abs(balance))).toFixed(2)));
            }} />
        );
      } },
  ];

  return (
    <div data-wc="apply-cash" className="p-4 space-y-4">
      <PageBreadcrumb pageTitle="Apply Cash" />

      {/* ---- Summary bar (visible when a cash entry is selected) ---- */}
      {selectedCash && (
        <div
          data-wc="apply-cash-summary"
          className="flex flex-wrap items-center gap-6 px-4 py-3 rounded-lg bg-slate-100 dark:bg-slate-800 border border-slate-200 dark:border-slate-700"
        >
          <div className="text-sm">
            <span className="text-slate-500 dark:text-slate-400">Cash:</span>{' '}
            <span className="font-mono font-medium text-slate-900 dark:text-white">
              {formatCurrency(cashAvailable)}
            </span>
          </div>
          <div className="text-sm">
            <span className="text-slate-500 dark:text-slate-400">Applied:</span>{' '}
            <span className="font-mono font-medium text-green-600 dark:text-green-400">
              {formatCurrency(totalApplied)}
            </span>
          </div>
          <div className="text-sm">
            <span className="text-slate-500 dark:text-slate-400">Remaining:</span>{' '}
            <span
              className={`font-mono font-medium ${
                overApplied
                  ? 'text-red-600 dark:text-red-400'
                  : 'text-slate-900 dark:text-white'
              }`}
            >
              {formatCurrency(remaining)}
            </span>
          </div>
          <div className="text-sm">
            <span className="text-slate-500 dark:text-slate-400">Customer:</span>{' '}
            <span className="font-medium text-slate-900 dark:text-white">
              {selectedCustomerName}
            </span>
          </div>
        </div>
      )}

      {/* ---- Two-pane layout ---- */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {/* ============================================================ */}
        {/*  LEFT PANE — Unapplied Cash                              */}
        {/* ============================================================ */}
        <ComponentCard
          title={`Unapplied Cash (${filteredCashEntries.length})`}
        >
          <div data-wc="apply-cash-left" className="p-2">
            {/* Filters */}
            <div className="flex flex-wrap items-center gap-2 mb-2 pb-2 border-b border-slate-200 dark:border-slate-700">
              <div className="relative flex-1 min-w-[140px]">
                <FaSearch className="absolute left-2 top-1/2 -translate-y-1/2 text-slate-400 text-xs" />
                <input
                  data-wc="apply-cash-search"
                  type="text"
                  placeholder="Search ref / customer..."
                  value={cashSearch}
                  onChange={(e) => setCashSearch(e.target.value)}
                  className="w-full pl-7 pr-2 py-1 text-xs border border-slate-300 dark:border-slate-600 rounded bg-white dark:bg-slate-800 text-slate-900 dark:text-white focus:ring-1 focus:ring-blue-500"
                />
              </div>
              <input
                type="date"
                value={filterDateFrom}
                onChange={(e) => setFilterDateFrom(e.target.value)}
                className="text-xs px-1 py-1 border border-slate-300 dark:border-slate-600 rounded bg-white dark:bg-slate-800 text-slate-900 dark:text-white"
                title="From date"
              />
              <input
                type="date"
                value={filterDateTo}
                onChange={(e) => setFilterDateTo(e.target.value)}
                className="text-xs px-1 py-1 border border-slate-300 dark:border-slate-600 rounded bg-white dark:bg-slate-800 text-slate-900 dark:text-white"
                title="To date"
              />
              <button
                onClick={loadCashEntries}
                disabled={loadingCashEntries}
                className="text-xs px-2 py-1 text-slate-600 dark:text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-700 rounded flex items-center gap-1"
                title="Refresh"
              >
                <FaSync className={loadingCashEntries ? 'animate-spin' : ''} />
              </button>
            </div>

            {/* Cash list */}
            {loadingCashEntries ? (
              <div className="flex items-center justify-center py-8 text-slate-400">
                <FaSpinner className="animate-spin mr-2" /> Loading cashEntries...
              </div>
            ) : filteredCashEntries.length === 0 ? (
              <div className="text-center py-8 text-slate-400 text-sm">
                No unapplied cash found
              </div>
            ) : (
              <div className="overflow-x-auto max-h-[500px] overflow-y-auto">
                <DbColumns<any>
                  storageKey="apply-cash:payments"
                  columns={cashColumns}
                  data={filteredCashEntries}
                  rowKey={(c) => c.id}
                  compact
                  openKey={selectedCash?.id ?? null}
                  onMoveRow={(c) => handleSelectCash(c)}
                  onOpenRow={(c) => handleSelectCash(c)}
                />
              </div>
            )}
          </div>
        </ComponentCard>

        {/* ============================================================ */}
        {/*  RIGHT PANE — Open Invoices for selected cash's customer   */}
        {/* ============================================================ */}
        <ComponentCard
          title={
            selectedCash
              ? `Open Invoices — ${selectedCustomerName} (${invoices.length})`
              : 'Open Invoices'
          }
        >
          <div data-wc="apply-cash-right" className="p-2">
            {!selectedCash ? (
              <div className="text-center py-12 text-slate-400 text-sm">
                Select a cash entry on the left to see open invoices
              </div>
            ) : (
              <>
                {/* Action bar */}
                <div className="flex flex-wrap items-center gap-2 mb-2 pb-2 border-b border-slate-200 dark:border-slate-700">
                  <button
                    onClick={handleAutoApply}
                    disabled={invoices.length === 0}
                    className="text-xs px-2 py-1 text-blue-600 hover:bg-blue-50 dark:hover:bg-blue-900/30 disabled:text-slate-400 disabled:hover:bg-transparent rounded flex items-center gap-1"
                    title="Apply to oldest invoices first until cash is exhausted"
                  >
                    <FaMagic /> Auto Apply (FIFO)
                  </button>
                  <button
                    onClick={handleClearAmounts}
                    disabled={applications.size === 0}
                    className="text-xs px-2 py-1 text-slate-600 hover:bg-slate-100 dark:hover:bg-slate-700 disabled:text-slate-400 disabled:hover:bg-transparent rounded flex items-center gap-1"
                  >
                    <FaEraser /> Clear
                  </button>
                  <div className="ml-auto flex items-center gap-3">
                    {applications.size > 0 && (
                      <span className="text-xs text-slate-500 dark:text-slate-400">
                        {applications.size} invoice(s) ={' '}
                        {formatCurrency(totalApplied)}
                      </span>
                    )}
                    <button
                      data-wc="apply-cash-submit"
                      onClick={handleSubmit}
                      disabled={
                        submitting ||
                        applications.size === 0 ||
                        overApplied
                      }
                      className="px-3 py-1.5 text-xs font-medium text-white bg-green-600 hover:bg-green-700 disabled:bg-slate-400 disabled:cursor-not-allowed rounded-lg transition-colors flex items-center gap-1"
                    >
                      {submitting ? (
                        <FaSpinner className="animate-spin" />
                      ) : (
                        <FaCheck />
                      )}
                      Submit
                    </button>
                  </div>
                </div>

                {/* Invoice list */}
                {loadingInvoices ? (
                  <div className="flex items-center justify-center py-8 text-slate-400">
                    <FaSpinner className="animate-spin mr-2" /> Loading
                    invoices...
                  </div>
                ) : invoices.length === 0 ? (
                  <div className="text-center py-8 text-slate-400 text-sm">
                    No open invoices for this customer
                  </div>
                ) : (
                  <div className="overflow-x-auto max-h-[500px] overflow-y-auto">
                    <DbColumns<any>
                      storageKey="apply-cash:invoices"
                      columns={invoiceColumns}
                      data={invoices}
                      rowKey={(inv) => inv.id}
                      compact
                      rowClassName={(inv) => (applications.get(inv.id) ? 'dg-row--up' : undefined)}
                      footer={
                        <tr className="dg-tfoot-row">
                          <td />
                          <td colSpan={3} style={{ textAlign: 'right' }}>Totals</td>
                          {/* Of the invoice balances the server sent: a summary of the rows shown */}
                          <td style={{ textAlign: 'right' }}>{formatCurrency(invoices.reduce((t, inv) => t + getInvoiceBalance(inv), 0))}</td>
                          <td />
                          <td style={{ textAlign: 'right' }}>{formatCurrency(totalApplied)}</td>
                        </tr>
                      }
                    />
                  </div>
                )}
              </>
            )}
          </div>
        </ComponentCard>
      </div>

    </div>
  );
};

export default ApplyCash;
