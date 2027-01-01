/* LastChecked: 2026-08-13 | WhereUsed: LinesCard | WhoCreated: Claude */
// Margin view panel — replaces main grid when active.
// Shows Item, Description, Qty, Price, Cost, Margin per line.
// Selection-aware totals: "Totals are for all lines if no lines are selected
// or only the lines selected." — WC2 behavior.
import React from 'react';
import { formatCurrency, formatPercent } from '@/utils/stringUtils';
import { given, sumGiven } from '@/utils/given';
import { lineKey } from '../../utils/lineHelpers';
import { costNote, type PostedCost } from '../../utils/postedCost';
import { DbColumns, type DbColumnDef } from '@/apps/common/components/panels/DbColumns';

interface MarginPanelProps {
  lines: any[];
  selectedIds: Set<number>;
  isSellSide: boolean;
  /** A journalized invoice's cost from the ledger, in place of its lines' cost. */
  posted?: PostedCost | null;
}


/** What is left of a price after its cost; undefined when either did not come. */
const lessGiven = (price?: number, cost?: number): number | undefined =>
  price === undefined || cost === undefined ? undefined : price - cost;

const marginStyle = (margin = 0): React.CSSProperties =>
  margin > 0
    ? { color: 'var(--db-accent-green)' }
    : margin < 0
      ? { color: 'var(--db-accent-red)' }
      : { color: 'var(--db-text-muted)' };

interface MarginRow { id: number; itemCode: string; description: string; qty?: number; price?: number; cost?: number; margin?: number }

// The shared list's columns (DbColumns): one row per line.
const COLUMNS: DbColumnDef<MarginRow>[] = [
  { key: 'item', label: 'item', width: '120px', className: 'font-mono', render: (r) => r.itemCode },
  { key: 'description', label: 'description', render: (r) => <span style={{ color: 'var(--db-text-muted)' }}>{r.description}</span> },
  { key: 'qty', label: 'qty', width: '60px', className: 'text-right', render: (r) => r.qty },
  { key: 'price', label: 'price', width: '90px', className: 'text-right', render: (r) => formatCurrency(r.price) },
  { key: 'cost', label: 'cost', width: '90px', className: 'text-right', render: (r) => formatCurrency(r.cost) },
  { key: 'margin', label: 'margin', width: '90px', className: 'text-right font-medium',
    render: (r) => <span style={marginStyle(r.margin)}>{r.margin ? formatCurrency(r.margin) : '—'}</span> },
];

const MarginPanel: React.FC<MarginPanelProps> = ({ lines, selectedIds, isSellSide, posted }) => {
  // Build margin rows from lines
  const rows: MarginRow[] = React.useMemo(() => {
    return lines.map((line, idx) => {
      const itemCode = line.item?.ida_item || line.ida_item || '—';
      const description = line.item?.description || line.description || '—';
      const qty = given(line.quantity?.active);
      const price = given(line.totals?.amount);
      const inLedger = posted?.lines?.[String(line.id)];
      const cost = posted ? inLedger?.cost
        : isSellSide ? given(line.totals?.cost) : price; // exec-side: cost is the primary value
      const margin = posted ? inLedger?.margin : lessGiven(price, cost);
      const id = lineKey(line, idx);        // as the grid's selection names it

      return { id, itemCode, description, qty, price, cost, margin };
    });
  }, [lines, isSellSide, posted]);

  // Selection-aware totals
  const activeRows = selectedIds.size > 0
    ? rows.filter(r => selectedIds.has(r.id))
    : rows;

  const totalPrice = sumGiven(activeRows.map((r) => r.price));
  // The whole invoice's posted cost is the server's, also when the ledger does not tell it by line.
  const whole = selectedIds.size > 0 ? null : posted;
  const totalCost = whole ? given(whole.cost) : sumGiven(activeRows.map((r) => r.cost));
  const totalMargin = whole ? given(whole.margin) : lessGiven(totalPrice, totalCost);
  const marginPct = whole ? given(whole.margin_pc)
    : totalPrice === undefined || totalMargin === undefined ? undefined
    : totalPrice > 0 ? (totalMargin / totalPrice) * 100 : 0;
  const selectionNote = selectedIds.size > 0
    ? `Totals for ${selectedIds.size} selected line${selectedIds.size > 1 ? 's' : ''}.`
    : 'Totals for all lines.';

  return (
    <div>
      <DbColumns<MarginRow>
        storageKey="panel:lines:margin"
        columns={COLUMNS}
        data={rows}
        rowKey={(r) => r.id}
        dimmed={(r) => selectedIds.size > 0 && !selectedIds.has(r.id)}
        compact
      />

      {/* Footer totals */}
      <div className="px-2 py-2 text-xs" style={{ background: 'var(--db-surface-alt)', borderTop: '2px solid var(--db-border)' }}>
        <div className="mb-1" style={{ color: 'var(--db-text-dim)' }}>{selectionNote}</div>
        <div className="grid grid-cols-4 gap-4 text-right">
          <div>
            <div style={{ color: 'var(--db-text-muted)' }}>amount</div>
            <div className="font-bold" style={{ color: 'var(--db-text)' }}>{formatCurrency(totalPrice)}</div>
          </div>
          <div>
            <div style={{ color: 'var(--db-text-muted)' }}>cost{posted ? `, ${costNote(posted)}` : ''}</div>
            <div className="font-bold" style={{ color: 'var(--db-text)' }}>{formatCurrency(totalCost)}</div>
          </div>
          <div>
            <div style={{ color: 'var(--db-text-muted)' }}>margin</div>
            <div className="font-bold" style={{ color: 'var(--db-accent-green)' }}>{formatCurrency(totalMargin)}</div>
          </div>
          <div>
            <div style={{ color: 'var(--db-text-muted)' }}>margin %</div>
            <div className="font-bold" style={{ color: 'var(--db-accent-green)' }}>{formatPercent(marginPct, 2)}</div>
          </div>
        </div>
      </div>
    </div>
  );
};

export default MarginPanel;
