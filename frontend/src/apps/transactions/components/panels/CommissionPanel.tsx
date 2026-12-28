/* LastChecked: 2026-08-13 | WhereUsed: LineCardRenderer | WhoCreated: Claude */
// Commission detail panel — shows per-line commission breakdown by rep.
// Selection-aware totals matching MarginPanel pattern.
// Hidden unless C toggle is active in footer bar.
import React from 'react';
import { formatCurrency, formatPercent } from '@/utils/stringUtils';
import { given, sumGiven } from '@/utils/given';
import { lineKey } from '../../utils/lineHelpers';
import { DbColumns, type DbColumnDef } from '@/apps/common/components/panels/DbColumns';

interface CommissionPanelProps {
  lines: any[];
  selectedIds: Set<number>;
  headerCommission?: any;
}


interface CommissionRow { id: number; itemCode: string; description: string; extended?: number; reps: any[]; total?: number; basis: string }

// The shared list's columns (DbColumns): one row per line, its first rep's rates.
const COLUMNS: DbColumnDef<CommissionRow>[] = [
  { key: 'item', label: 'item', width: '120px', className: 'font-mono', render: (r) => r.itemCode },
  { key: 'description', label: 'description', className: 'db-text-muted', render: (r) => r.description },
  { key: 'extended', label: 'extended', width: '90px', className: 'text-right', render: (r) => formatCurrency(r.extended) },
  { key: 'reps', label: 'rep(s)', width: '140px', className: 'db-text-muted',
    render: (r) => r.reps.length ? r.reps.map((rep: any) => rep.name || rep.rep_ida).join(', ') : '—' },
  { key: 'rate', label: 'rate', width: '60px', className: 'text-right', render: (r) => r.reps[0] ? `${r.reps[0].rate_pct}%` : '—' },
  { key: 'eff', label: 'eff %', width: '60px', className: 'text-right', render: (r) => r.reps[0] ? formatPercent(r.reps[0].effective_rate, 2) : '—' },
  { key: 'commission', label: 'commission', width: '90px', className: 'text-right font-medium db-text-purple',
    render: (r) => <span className={r.reps.some((rep: any) => rep.override) ? 'italic' : ''}>{r.total ? formatCurrency(r.total) : '—'}</span> },
];

const CommissionPanel: React.FC<CommissionPanelProps> = ({ lines, selectedIds }) => {
  // Build rows from lines — one row per line, showing primary rep info
  const rows: CommissionRow[] = React.useMemo(() => {
    return lines.map((line, idx) => {
      const itemCode = line.item?.ida_item || line.ida_item || '—';
      const description = line.item?.description || line.description || '—';
      const extended = given(line.totals?.amount);
      const comm = line.commission || {};
      const reps = comm.reps || [];
      // A line with no rep earns no commission: 0, not missing.
      const total = reps.length ? given(comm.total) : 0;
      const basis = comm.basis || '';
      const id = lineKey(line, idx);        // as the grid's selection names it

      return { id, itemCode, description, extended, reps, total, basis };
    });
  }, [lines]);

  // Selection-aware
  const activeRows = selectedIds.size > 0
    ? rows.filter(r => selectedIds.has(r.id))
    : rows;

  const totalExtended = sumGiven(activeRows.map((r) => r.extended));
  const totalCommission = sumGiven(activeRows.map((r) => r.total));
  const commPct = totalExtended === undefined || totalCommission === undefined ? undefined
    : totalExtended > 0 ? (totalCommission / totalExtended) * 100 : 0;
  const selectionNote = selectedIds.size > 0
    ? `Totals for ${selectedIds.size} selected line${selectedIds.size > 1 ? 's' : ''}.`
    : 'Totals for all lines.';

  // Aggregate by rep across active lines
  const repSummary = React.useMemo(() => {
    const byRep: Record<number, { name: string; ida: string; rate: number; split: number; effRate: number; amount?: number; basis: string; override: boolean }> = {};
    activeRows.forEach(row => {
      row.reps.forEach((rep: any) => {
        const rid = rep.rep_id || 0;
        if (!byRep[rid]) {
          byRep[rid] = {
            name: rep.name || rep.rep_ida || `Rep #${rid}`,
            ida: rep.rep_ida || '',
            rate: rep.rate_pct || 0,
            split: rep.split_pct || 100,
            effRate: rep.effective_rate || 0,
            amount: 0,
            basis: rep.basis || '',
            override: false,
          };
        }
        byRep[rid].amount = sumGiven([byRep[rid].amount, rep.amount]);
        if (rep.override) byRep[rid].override = true;
      });
    });
    return Object.values(byRep);
  }, [activeRows]);

  const hasData = rows.some(r => r.reps.length > 0);

  if (!hasData) {
    return (
      <div className="text-center py-6 text-sm db-text-dim">
        No commission data. Commission populates when customer has rep assignments.
      </div>
    );
  }

  return (
    <div>
      {/* Rep summary cards */}
      {repSummary.length > 0 && (
        <div className="px-3 py-2 db-border-bottom" style={{ background: 'color-mix(in srgb, var(--db-accent-purple) 10%, transparent)' }}>
          <div className="text-[10px] font-medium mb-1 db-text-purple">Representatives</div>
          <div className="flex flex-wrap gap-3">
            {repSummary.map((rep, i) => (
              <div key={i} className="rounded px-3 py-1.5 text-xs db-panel">
                <div className="font-medium db-text">
                  {rep.name}
                  {rep.override && <span className="ml-1 text-[9px] db-text-gold">(override)</span>}
                </div>
                <div className="flex gap-3 mt-0.5 db-text-muted">
                  <span>Rate: {formatPercent(rep.rate)}</span>
                  {rep.split < 100 && <span>Split: {formatPercent(rep.split, 0)}</span>}
                  <span>Eff: {formatPercent(rep.effRate, 2)}</span>
                  <span className="font-medium db-text-purple">{formatCurrency(rep.amount)}</span>
                  <span className="db-text-dim">{rep.basis}</span>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Per-line table */}
      <DbColumns<CommissionRow>
        storageKey="panel:lines:commission"
        columns={COLUMNS}
        data={rows}
        rowKey={(r) => r.id}
        dimmed={(r) => selectedIds.size > 0 && !selectedIds.has(r.id)}
        compact
      />

      {/* Footer totals */}
      <div className="px-2 py-2 text-xs db-bg-surface-alt" style={{ borderTop: '2px solid var(--db-border)' }}>
        <div className="mb-1 db-text-dim">{selectionNote}</div>
        <div className="grid grid-cols-3 gap-4 text-right">
          <div>
            <div className="db-text-muted">Sales</div>
            <div className="font-bold db-text">{formatCurrency(totalExtended)}</div>
          </div>
          <div>
            <div className="db-text-muted">Commission</div>
            <div className="font-bold db-text-purple">{formatCurrency(totalCommission)}</div>
          </div>
          <div>
            <div className="db-text-muted">Effective %</div>
            <div className="font-bold db-text-purple">{formatPercent(commPct, 2)}</div>
          </div>
        </div>
      </div>
    </div>
  );
};

export default CommissionPanel;
