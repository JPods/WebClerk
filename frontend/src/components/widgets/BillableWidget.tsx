/**
 * BillableWidget — form/detail widget for action.config.billable
 *
 * Renders billing configuration: who is billed, rate, estimates vs actuals,
 * product set, invoice linkage, Alice learning signal.
 *
 * Data shape: ActionBillable schema from action.py
 */
import React, { useCallback, useMemo, useState, useEffect } from "react";
import type { WidgetProps } from "./types";
import { getRecords, getTimeBillingItems, refusedFrom } from "@/api/wcapi";

interface ActionBillable {
  model_name?: string;
  ida?: string;
  record_id?: number | null;
  order_line?: number | null;
  customer_id?: number | null;
  contact_id?: number | null;
  company?: string;
  attention?: string;
  is_billable?: boolean;
  rate?: number | null;
  rate_unit?: string;
  currency?: string;
  skill_category?: string;
  activity?: string;
  hours_estimated?: number | null;
  hours_actual?: number | null;
  total_estimated?: number | null;
  total_actual?: number | null;
  variance_pct?: number | null;
  product_set?: number[];
  invoice_id?: number | null;
  invoice_line?: number | null;
  estimate_source?: string | null;
  estimate_confidence?: number | null;
}

const ESTIMATE_SOURCES = ["alice", "user", "historical"];

function ensureBillable(raw: any): ActionBillable {
  if (!raw || typeof raw !== "object") return { is_billable: true, rate_unit: "hour", currency: "USD" };
  return {
    is_billable: raw.is_billable ?? true,
    rate_unit: raw.rate_unit || "hour",
    currency: raw.currency || "USD",
    ...raw,
  };
}

function formatCurrency(val: number | null | undefined, currency: string): string {
  if (val == null) return "---";
  return new Intl.NumberFormat(undefined, { style: "currency", currency }).format(val);
}



// ── Rate select from time_billing items ────────────────────────────────

interface RateSelectProps {
  billable: ActionBillable;
  patch: (updates: Partial<ActionBillable>) => void;
  disabled?: boolean;
}

const RateSelect: React.FC<RateSelectProps> = ({ billable, patch, disabled }) => {
  const [items, setItems] = useState<any[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [problem, setProblem] = useState('');

  // Load the time items (cached — rarely changes)
  useEffect(() => {
    if (loaded) return;
    setLoaded(true);
    getTimeBillingItems()
      .then((list) => setItems(Array.isArray(list) ? list : []))
      .catch((err) => setProblem(refusedFrom(err, 'Could not read the time items.').message));
  }, [loaded]);

  const selectItem = (e: React.ChangeEvent<HTMLSelectElement>) => {
    const itemId = Number(e.target.value);
    if (!itemId) return;
    const item = items.find((i: any) => i.id === itemId);
    if (!item) return;
    const svc = item.config?.service || {};
    const billing = svc.billing || {};
    patch({
      rate: item.price?.base ?? billing.rate ?? null,
      rate_unit: billing.rate_unit || (item.uom === 'HR' ? 'hour' : item.uom === 'DAY' ? 'day' : 'unit'),
      skill_category: svc.skill_category || '',
      activity: svc.activity || '',
      product_set: [item.id],
    });
  };

  // Find currently selected item by matching product_set
  const selectedId = String(billable.product_set?.[0] ?? '');

  // Selected item details
  const selectedItem = items.find((i: any) => String(i.id) === selectedId);

  return (
    <div className="flex items-center gap-2 mt-1.5" data-wc="bill-to-item"
      onClick={(e) => e.stopPropagation()}
    >
      <label className="text-[10px] flex-shrink-0" style={{ color: 'var(--db-text-dim)' }}
        title="A time item: choosing one sets the rate, its unit and the description">item</label>
      <select
        className="text-xs rounded border px-1.5 py-0.5"
        style={{ borderColor: 'var(--db-border)', background: 'var(--db-surface)', color: 'var(--db-text)', minWidth: 130 }}
        value={selectedId}
        onChange={selectItem}
        disabled={disabled}
      >
        <option value="">{problem || 'a time item…'}</option>
        {items.map((item: any) => (
          <option key={item.id} value={String(item.id)}>{item.name}{item.price?.base != null ? ` · ${item.price.base}/${(item.uom || '').toLowerCase()}` : ''}</option>
        ))}
      </select>
      <label className="text-[10px] flex-shrink-0" style={{ color: 'var(--db-text-dim)' }}>rate</label>
      <input
        className="text-xs rounded border px-1.5 py-0.5 font-medium"
        style={{ borderColor: 'var(--db-border)', background: 'var(--db-surface)', color: 'var(--db-text)', width: 60 }}
        type="number"
        step="1"
        value={billable.rate ?? ''}
        onChange={(e) => patch({ rate: e.target.value === '' ? null : Number(e.target.value) })}
        disabled={disabled}
      />
      <label className="text-[10px] flex-shrink-0" style={{ color: 'var(--db-text-dim)' }}>description</label>
      <input
        className="text-xs rounded border px-1.5 py-0.5 flex-1"
        style={{ borderColor: 'var(--db-border)', background: 'var(--db-surface)', color: 'var(--db-text)' }}
        type="text"
        value={billable.activity || selectedItem?.description || ''}
        onChange={(e) => patch({ activity: e.target.value })}
        disabled={disabled}
      />
    </div>
  );
};

// ── Bill-to — a document, named by its model and ida ──────────────────
// The customer is the order's, shown so the person can see they chose the right one; a line of the
// order is offered, not required. With no order, whether the time is billable is the person's
// choice, and it may go straight on an invoice (Bill, 2026-12-19, Q395). The server is the truth.

const BILL_MODELS = ["order"];

interface BillToSectionProps {
  billable: ActionBillable;
  patch: (updates: Partial<ActionBillable>) => void;
  disabled?: boolean;
}

const lineName = (l: any): string => l?.item?.description || l?.item?.ida_item || `Line ${l?.line_number ?? l?.id}`;

const BillToSection: React.FC<BillToSectionProps> = ({ billable, patch, disabled }) => {
  const [orders, setOrders] = useState<any[]>([]);
  const [lines, setLines] = useState<any[]>([]);
  const [typed, setTyped] = useState(billable.ida || '');
  const [missing, setMissing] = useState('');

  useEffect(() => { setTyped(billable.ida || ''); }, [billable.ida]);
  useEffect(() => {
    getRecords("order", { status: "open", limit: 200 })
      .then((res: any) => setOrders(res?.results || []))
      .catch(() => { /* the ida can still be typed */ });
  }, []);
  useEffect(() => {
    if (!billable.record_id) { setLines([]); return; }
    let alive = true;
    getRecords("order_line", { order_id: billable.record_id, limit: 200 })
      .then((res: any) => { if (alive) setLines(res?.results || []); })
      .catch(() => { if (alive) setLines([]); });
    return () => { alive = false; };
  }, [billable.record_id]);

  const take = useCallback(async (raw: string) => {
    const ida = raw.trim();
    if (ida === (billable.ida || '')) { setMissing(''); return; }
    if (!ida) {
      setMissing('');
      patch({ ida: '', record_id: null, order_line: null,
        customer_id: null, contact_id: null, company: '', attention: '' });
      return;
    }
    const same = (o: any) => String(o?.ida || '').toLowerCase() === ida.toLowerCase();
    let order = orders.find(same);
    if (!order) {
      const res: any = await getRecords("order", { ida, limit: 5 }).catch(() => null);
      order = (res?.results || []).find(same);
    }
    if (!order) { setMissing(ida); return; }
    setMissing('');
    patch({
      model_name: 'order', ida: order.ida, record_id: order.id, order_line: null, is_billable: true,
      customer_id: order.customer_id ?? order.customer ?? null,
      contact_id: order.contact_id ?? order.contact ?? null,
      company: order.company?.name || '', attention: order.attention || '',
    });
  }, [billable.ida, orders, patch]);

  const takeLine = (e: React.ChangeEvent<HTMLSelectElement>) => {
    const id = Number(e.target.value) || null;
    const line = lines.find((l) => Number(l.id) === id);
    if (!line) { patch({ order_line: null }); return; }
    const itemId = Number(line.item_fk_id ?? line.item_fk) || null;
    patch({
      order_line: id,
      ...(line.price?.unit != null ? { rate: Number(line.price.unit), rate_unit: 'hour' } : {}),
      ...(itemId ? { product_set: [itemId] } : {}),
      activity: lineName(line),
    });
  };

  const field: React.CSSProperties = { borderColor: 'var(--db-border)', background: 'var(--db-surface)', color: 'var(--db-text)' };
  const dim: React.CSSProperties = { color: 'var(--db-text-dim)' };
  const hasOrder = !!billable.record_id;

  return (
    <div
      className="rounded-lg border px-3 py-2"
      style={{ borderColor: 'var(--db-border)', background: 'var(--db-surface-alt)' }}
      data-wc="bill-to"
    >
      <div className="flex items-center gap-2 flex-wrap" onClick={(e) => e.stopPropagation()}>
        <span className="font-bold db-font-sm" style={{ color: 'var(--db-text)' }}>bill to</span>
        <select
          className="text-xs rounded border px-1.5 py-0.5" style={field} data-wc="bill-to-model"
          value={billable.model_name || 'order'} onChange={(e) => patch({ model_name: e.target.value })}
          disabled={disabled} title="What the time is billed to"
        >
          {BILL_MODELS.map((m) => <option key={m} value={m}>{m}</option>)}
        </select>
        <input
          className="text-xs rounded border px-1.5 py-0.5" style={{ ...field, width: 110 }} data-wc="bill-to-ida"
          list="bill-to-orders" placeholder="order ida…" value={typed} disabled={disabled}
          title="The order this time is billed to. With none, approved time can go straight on an invoice."
          onChange={(e) => setTyped(e.target.value)}
          onBlur={(e) => take(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); take((e.target as HTMLInputElement).value); } }}
        />
        <datalist id="bill-to-orders">
          {orders.map((o) => <option key={o.id} value={o.ida}>{o.company?.name || ''}</option>)}
        </datalist>
        {hasOrder ? (
          <span className="text-xs" data-wc="bill-to-customer" style={{ color: 'var(--db-text)' }}
            title="The order's customer">
            {billable.company || 'no customer on the order'}
            {billable.attention && billable.attention !== billable.company ? <span style={dim}> · {billable.attention}</span> : null}
          </span>
        ) : (
          <span className="text-xs italic" data-wc="bill-to-none" style={dim}>
            {missing ? `There is no order ${missing}.` : 'no order: approved time can go straight on an invoice'}
          </span>
        )}
      </div>
      {hasOrder && lines.length > 0 && (
        <div className="flex items-center gap-2 mt-1.5" onClick={(e) => e.stopPropagation()}>
          <label className="text-[10px] flex-shrink-0" style={dim}
            title="Optional. A line of the order gives the rate and the item">line</label>
          <select
            className="text-xs rounded border px-1.5 py-0.5" style={{ ...field, minWidth: 180 }} data-wc="bill-to-line"
            value={String(billable.order_line ?? '')} onChange={takeLine} disabled={disabled}
          >
            <option value="">any line of the order…</option>
            {lines.map((l) => (
              <option key={l.id} value={String(l.id)}>
                {lineName(l)}{l.price?.unit != null ? ` · ${l.price.unit}` : ''}
              </option>
            ))}
          </select>
        </div>
      )}
      {/* what is billed: a time item, its rate and description */}
      <RateSelect billable={billable} patch={patch} disabled={disabled} />
    </div>
  );
};

// ── Main widget ────────────────────────────────────────────────────────

export const BillableWidget: React.FC<WidgetProps> = ({ value, onChange, disabled }) => {
  const billable = useMemo(() => ensureBillable(value), [value]);

  const patch = useCallback(
    (updates: Partial<ActionBillable>) => {
      const next = { ...billable, ...updates };
      // Auto-compute totals when rate and hours change
      if (next.rate != null && next.rate_unit === "hour") {
        if (next.hours_estimated != null) {
          next.total_estimated = Math.round(next.rate * next.hours_estimated * 100) / 100;
        }
        if (next.hours_actual != null) {
          next.total_actual = Math.round(next.rate * next.hours_actual * 100) / 100;
        }
      }
      // Auto-compute variance
      if (next.hours_estimated && next.hours_actual) {
        next.variance_pct =
          Math.round(((next.hours_actual - next.hours_estimated) / next.hours_estimated) * 10000) / 100;
      }
      onChange(next);
    },
    [billable, onChange]
  );

  const numChange = (field: keyof ActionBillable) => (e: React.ChangeEvent<HTMLInputElement>) => {
    const raw = e.target.value;
    patch({ [field]: raw === "" ? null : Number(raw) } as any);
  };

  const strChange = (field: keyof ActionBillable) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => {
    patch({ [field]: e.target.value } as any);
  };

  const inp = "text-xs rounded border px-1.5 py-0.5";
  const is = { borderColor: 'var(--db-border)', background: 'var(--db-surface)', color: 'var(--db-text)' } as React.CSSProperties;
  const lbl = "text-[10px] flex-shrink-0";
  const ls = { color: 'var(--db-text-dim)' };
  const val = "text-xs";
  const row = "flex items-center gap-2 py-0.5";

  return (
    <div className="space-y-1">
      {/* Row 1: bill to — customer, company, attention, and the time item billed */}
      <BillToSection billable={billable} patch={patch} disabled={disabled} />

      {/* Row 3: hours est/actual + totals est/actual + variance */}
      <div className={row}>
        <label className={lbl} style={ls}>hrs_est</label>
        <input className={inp} style={{ ...is, width: 55 }} type="number" step="0.25"
          value={billable.hours_estimated ?? ''} onChange={numChange('hours_estimated')} disabled={disabled} />
        <label className={lbl} style={ls}>hrs_act</label>
        <input className={inp} style={{ ...is, width: 55 }} type="number" step="0.25"
          value={billable.hours_actual ?? ''} onChange={numChange('hours_actual')} disabled={disabled} />
        <label className={lbl} style={ls}>tot_est</label>
        <span className={val} style={{ color: 'var(--db-text)' }}>{formatCurrency(billable.total_estimated, billable.currency || 'USD')}</span>
        <label className={lbl} style={ls}>tot_act</label>
        <span className={val} style={{ color: 'var(--db-text)' }}>{formatCurrency(billable.total_actual, billable.currency || 'USD')}</span>
        {billable.variance_pct != null && (
          <>
            <label className={lbl} style={ls}>var</label>
            <span className="text-xs font-semibold" style={{
              color: billable.variance_pct > 10 ? 'var(--db-accent-red)'
                : billable.variance_pct < -10 ? 'var(--db-accent-green)' : 'var(--db-text)',
            }}>
              {billable.variance_pct > 0 ? '+' : ''}{billable.variance_pct.toFixed(1)}%
            </span>
          </>
        )}
      </div>

      {/* Row 4: source + confidence + linkage */}
      <div className={row}>
        <label className={lbl} style={ls}>source</label>
        <select className={inp} style={{ ...is, minWidth: 70 }}
          value={billable.estimate_source || ''} onChange={strChange('estimate_source')} disabled={disabled}>
          <option value="">—</option>
          {ESTIMATE_SOURCES.map((s) => <option key={s} value={s}>{s}</option>)}
        </select>
        <label className={lbl} style={ls}>confidence</label>
        <input className={inp} style={{ ...is, width: 40 }} type="number" min={1} max={10}
          value={billable.estimate_confidence ?? ''} onChange={numChange('estimate_confidence')} disabled={disabled} />
        {billable.invoice_id && (
          <><label className={lbl} style={ls}>invoice</label><span className={val} style={ls}>#{billable.invoice_id}</span></>
        )}
        {billable.product_set && billable.product_set.length > 0 && (
          <><label className={lbl} style={ls}>items</label><span className={val} style={ls}>{billable.product_set.join(', ')}</span></>
        )}
      </div>
    </div>
  );
};

export default BillableWidget;
