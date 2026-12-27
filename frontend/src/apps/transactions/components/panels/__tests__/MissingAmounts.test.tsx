// @vitest-environment jsdom
// Cost is withheld from some roles, and an amount may not have been worked out. A panel then shows
// nothing: "cost $0.00, margin 100%" is a false figure.
import { describe, expect, it, vi } from 'vitest';
import { render } from '@testing-library/react';

vi.mock('@/apps/common/components/panels/DbColumns', () => ({
  DbColumns: ({ columns, data }: any) => (
    <table><tbody>{data.map((r: any, i: number) => (
      <tr key={i}>{columns.map((c: any) => <td key={c.key} data-col={c.key}>{c.render(r)}</td>)}</tr>))}</tbody></table>),
}));
// The reader may see and edit every field: what a role is held from has tests of its own.
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({ loading: false, canViewModel: () => true, canViewField: () => true, canEditField: () => true, viewRefusal: () => null }) }));
vi.mock('@/apps/common/components/CollapsiblePanel', () => ({ usePanelFrame: () => {} }));

import MarginPanel from '../MarginPanel';
import CommissionPanel from '../CommissionPanel';
import FinancialsPanel from '@/apps/common/components/panels/FinancialsPanel';

const text = (el: Element) => el.textContent ?? '';
const cell = (c: Element, row: number, col: string) => text(c.querySelectorAll(`[data-col=${col}]`)[row]);

describe('MarginPanel', () => {
  const margin = (lines: any[]) => render(<MarginPanel lines={lines} selectedIds={new Set()} isSellSide />).container;
  it('works out a margin when the cost is there', () => {
    const c = margin([{ id: 1, quantity: { active: 1 }, totals: { amount: 100, cost: 60 } }]);
    expect(cell(c, 0, 'margin')).toBe('$40.00');
    expect(text(c)).toContain('40.00%');
  });
  it('states neither cost nor margin when the cost did not come', () => {
    const c = margin([{ id: 1, quantity: { active: 1 }, totals: { amount: 100 } }, { id: 2, quantity: { active: 1 }, totals: { amount: 5, cost: 2 } }]);
    expect(cell(c, 0, 'price')).toBe('$100.00');
    expect(cell(c, 0, 'cost')).toBe('');
    expect(cell(c, 0, 'margin')).toBe('—');
    expect(text(c)).toContain('$105.00');
    expect(text(c)).not.toMatch(/\$0\.00|100\.00%|\d%/);
  });
});

describe('CommissionPanel', () => {
  const rep = { rep_id: 1, name: 'Kim', rate_pct: 5, effective_rate: 5 };
  const panel = (lines: any[]) => text(render(<CommissionPanel lines={lines} selectedIds={new Set()} />).container);
  it('sums the lines, and a line with no rep earns nothing', () => {
    const said = panel([{ id: 1, totals: { amount: 100 }, commission: { reps: [{ ...rep, amount: 5 }], total: 5 } }, { id: 2, totals: { amount: 100 } }]);
    expect(said).toContain('$200.00');
    expect(said).toContain('2.50%');
  });
  it('gives no sum when a line amount or a commission did not come', () => {
    const said = panel([{ id: 1, commission: { reps: [rep] } }]);
    expect(said).not.toMatch(/\$/);
    expect(said).not.toContain('0.00%');
  });
});

describe('FinancialsPanel', () => {
  it('shows no figure and no arrow for what did not come', () => {
    const { container } = render(<FinancialsPanel modelName="invoice" totals={{} as any} />);
    expect(text(container)).not.toMatch(/\$\d/);
    expect(container.querySelectorAll('.db-text-green, .db-text-red')).toHaveLength(0);
  });
  it('shows a true 0 balance as 0', () => {
    expect(text(render(<FinancialsPanel modelName="invoice" totals={{ received: 0, balance: 0 } as any} />).container)).toContain('Balance$0.00');
  });
});
