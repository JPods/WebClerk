/**
 * RelatedTransactionsPanel — the documents around this one, a tab per kind (Bill, 2026-10-25:
 * an order shows its quote, invoices, purchases and payments).
 *
 * Related means linked: up the parent_model/parent_id chain (the quote an order came from),
 * down it (what was converted from this document, and from those — a quote's orders'
 * invoices, an order's invoices' payments), and payments by their own document link
 * (cash.invoice / .purchase / .receipt). Reads go through the one read channel, and only for the
 * kinds this login's role views: a rep is shown quotes, orders and invoices, and no payments tab.
 */
import React, { useCallback, useEffect, useState } from 'react';
import { getRecord, getRecords, RecordNotFound } from '@/api/wcapi';
import { useWindowManager } from '@/context/WindowManagerContext';
import { usePermissions } from '@/context/PermissionsContext';
import { formatCurrency } from '@/utils/stringUtils';
import { signedCash } from '@/apps/transactions/utils/signedCash';
import { PanelFrame } from '@/apps/common/components/CollapsiblePanel';
import { DbColumns, type DbColumnDef } from '@/apps/common/components/panels/DbColumns';
import { usePanelOpen } from '@/hooks/usePanelAdd';

type Rec = Record<string, any>;

/** The tabs each document shows, in order. */
const RELATED_TABS: Record<string, string[]> = {
  quote: ['order', 'invoice'],
  order: ['quote', 'invoice', 'purchase', 'workorder', 'cash'],
  invoice: ['cash', 'order', 'quote'],     // payments first: what settled it (Bill, 2026-10-27)
  purchase: ['order', 'receipt', 'cash'],
  receipt: ['purchase', 'cash'],
  workorder: ['order'],
};

const LABELS: Record<string, string> = {
  quote: 'Quote', order: 'Order', invoice: 'Invoice', purchase: 'Purchase',
  workorder: 'Work Order', receipt: 'Receipt', cash: 'Payment',
};

/** The documents a payment names directly (cash.<field> = id). */
const CASH_LINK_FIELDS = new Set(['invoice', 'purchase', 'receipt']);

const amountOf = (model: string, r: Rec) =>
  model === 'cash' ? signedCash(r) : Number(r.totals?.total ?? 0);

// dt_ fields are UTC epoch ms; cash.dt_cash is still a datetime (ISO string), so read both.
const dateOf = (r: Rec) => {
  const v = r.dt_cash || r.dt_created;
  const d = v ? new Date(typeof v === 'string' && !/^\d+$/.test(v) ? v : Number(v)) : null;
  return d && !isNaN(d.getTime()) ? d.toLocaleDateString() : '—';
};

async function childrenOf(model: string, id: number, childModel: string): Promise<Rec[]> {
  const res: any = await getRecords(childModel, { parent_model: model, parent_id: id, limit: 100 });
  return res?.results || [];
}

async function paymentsNaming(model: string, id: number): Promise<Rec[]> {
  if (!CASH_LINK_FIELDS.has(model)) return [];
  const res: any = await getRecords('cash', { [model]: id, limit: 100 });
  return res?.results || [];
}

async function ancestorsOf(record: Rec, views: (model: string) => boolean): Promise<{ model: string; rec: Rec }[]> {
  const found: { model: string; rec: Rec }[] = [];
  let model = record.parent_model, id = record.parent_id;
  for (let hops = 0; model && id && views(model) && hops < 5; hops++) {
    // One this login does not see (another rep's quote), or that was deleted, is not found: the chain ends there. The
    // server answers both with no record, which getRecord throws as RecordNotFound (live test 2027-01-01).
    const resp: any = await getRecord(model, id).catch((err: any) => {
      if (err instanceof RecordNotFound) return null;
      throw err;
    });
    const rec = resp?.record || resp;
    if (!rec?.id) break;
    found.push({ model, rec });
    model = rec.parent_model; id = rec.parent_id;
  }
  return found;
}

/** Every related document, grouped by model. */
async function loadRelated(modelName: string, record: Rec, tabs: string[],
  views: (model: string) => boolean): Promise<Record<string, Rec[]>> {
  const byModel: Record<string, Map<number, Rec>> = Object.fromEntries(tabs.map((t) => [t, new Map()]));
  const add = (m: string, recs: Rec[]) => { if (byModel[m]) recs.forEach((r) => byModel[m].set(r.id, r)); };

  for (const { model, rec } of await ancestorsOf(record, views)) add(model, [rec]);

  // Down two levels: this document's children, and theirs.
  const docTabs = tabs.filter((t) => t !== 'cash');
  const childModels = ['order', 'invoice', 'purchase', 'workorder', 'receipt'].filter(views);
  const level1 = await Promise.all(childModels.map(async (m) => ({ m, recs: await childrenOf(modelName, record.id, m) })));
  for (const { m, recs } of level1) add(m, recs);
  for (const { m, recs } of level1.filter((x) => x.recs.length)) {
    for (const r of recs) {
      for (const g of docTabs) add(g, await childrenOf(m, r.id, g));
    }
  }

  if (byModel.cash) {
    add('cash', await childrenOf(modelName, record.id, 'cash'));
    add('cash', await paymentsNaming(modelName, record.id));
    for (const m of ['invoice', 'purchase', 'receipt']) {
      for (const r of byModel[m]?.values() || []) add('cash', await paymentsNaming(m, r.id));
    }
  }
  return Object.fromEntries(Object.entries(byModel).map(([m, map]) => [m, [...map.values()]]));
}

/** The shared list's columns for one kind (DbColumns); a payment shows its amount, a document
 *  its total and balance. */
const columnsFor = (model: string): DbColumnDef<Rec>[] => [
  { key: 'ida', label: LABELS[model] || model, width: '110px', className: 'font-mono db-text-accent', render: (r) => r.ida || `#${r.id}` },
  { key: 'status', label: 'status', width: '90px', render: (r) => r.status || '—' },
  { key: 'date', label: 'date', width: '90px', render: dateOf },
  { key: 'amount', label: model === 'cash' ? 'amount' : 'total', width: '100px', className: 'text-right font-mono',
    render: (r) => formatCurrency(amountOf(model, r)) },
  ...(model === 'cash' ? [] : [{ key: 'balance', label: 'balance', width: '100px', className: 'text-right font-mono',
    render: (r: Rec) => formatCurrency(Number(r.totals?.balance ?? 0)) }]),
];

interface Props {
  modelName: string;
  record: Rec;
  /** Stay in-panel (flight simulator); otherwise a window opens. */
  onNavigate?: (model: string, id: number) => void;
}

const RelatedTransactionsPanel: React.FC<Props> = ({ modelName, record, onNavigate }) => {
  const { viewRefusal, loading: accessLoading } = usePermissions();
  const tabs = (RELATED_TABS[modelName] || []).filter((t) => !viewRefusal(t));
  const windowManager = useWindowManager();
  const [related, setRelated] = useState<Record<string, Rec[]> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [chosen, setActive] = useState(tabs[0]);
  const active = tabs.includes(chosen) ? chosen : tabs[0];

  const load = useCallback(async () => {
    if (!record?.id || !tabs.length || accessLoading) return;
    setError(null);
    try {
      const found = await loadRelated(modelName, record, tabs, (m) => !viewRefusal(m));
      setRelated(found);
      setActive((a) => (found[a]?.length ? a : tabs.find((t) => found[t]?.length) || a));
    } catch (err: any) {
      setError(err?.response?.data?.message || err?.message || 'Related documents could not be read');
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [modelName, record?.id, record?.parent_id, record?.parent_model, accessLoading, viewRefusal]);

  useEffect(() => { load(); }, [load]);
  const opener = usePanelOpen(active || 'order');

  if (!tabs.length || !record?.id) return null;

  const open = (model: string, r: Rec) => {
    if (onNavigate) { onNavigate(model, r.id); return; }
    windowManager.ensureWindow(`/${model}/${r.id}`, `${LABELS[model] || model} ${r.ida || `#${r.id}`}`);
  };

  const rows = related?.[active] || [];
  const total = related ? Object.values(related).reduce((n, list) => n + list.length, 0) : undefined;
  // The one frame draws the header, count, collapse and status; the tabs are this panel's own.
  return (
    <div data-wc="related-transactions" className="no-print">
      <PanelFrame
        label="Related"
        storageKey={`panel_${modelName}_related`}
        badge={total}
        keepMounted
        headerActions={<button type="button" onClick={load} title="Reload" className="text-xs db-text-dim px-2">↻</button>}
        status={{ loading: !related && !error, error, onRetry: load }}
      >
        <div className="flex items-center gap-1 border-b db-border-color mb-1">
          {tabs.map((t) => {
            const n = related?.[t]?.length ?? 0;
            return (
              <button key={t} onClick={() => setActive(t)}
                className={`px-3 py-1 text-xs rounded-t ${t === active ? 'db-bg-row-active db-text-accent font-semibold' : 'db-text-muted'}`}>
                {LABELS[t]} <span className="db-text-dim">({n})</span>
              </button>
            );
          })}
        </div>
        {!rows.length ? (
          <div className="p-3 text-xs db-text-dim">No {LABELS[active].toLowerCase()} linked to this {modelName}.</div>
        ) : (
          <DbColumns<Rec>
            storageKey={`panel:${modelName}:related:${active}`}
            columns={columnsFor(active)}
            data={rows}
            rowKey={(r) => r.id}
            onOpenRow={(r) => open(active, r)}
            onOpenWindow={(r) => opener.openWindow(r.id)}
            compact
          />
        )}
      </PanelFrame>
    </div>
  );
};

export default RelatedTransactionsPanel;
