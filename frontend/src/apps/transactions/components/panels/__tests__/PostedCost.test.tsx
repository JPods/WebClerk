// @vitest-environment jsdom
// A journalized invoice's margin is worked from the cost in the ledger, which the server sends (Q918, live walk
// 2027-01-01: 1073-inv showed cost 18.00 and margin -4.48 where 9.54 was posted).
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render } from '@testing-library/react';

const { role } = vi.hoisted(() => ({ role: { sees: true } }));
vi.mock('@/apps/common/components/panels/DbColumns', () => ({
  DbColumns: ({ columns, data }: any) => (
    <table><tbody>{data.map((r: any, i: number) => (
      <tr key={i}>{columns.map((c: any) => <td key={c.key} data-col={c.key}>{c.render(r)}</td>)}</tr>))}</tbody></table>),
}));
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({ canViewField: () => role.sees }) }));
vi.mock('@/apps/common/components/CollapsiblePanel', () => ({ usePanelFrame: () => {} }));

import MarginPanel from '../MarginPanel';
import FinancialsPanel from '@/apps/common/components/panels/FinancialsPanel';
import { DISPLAY_ONLY_KEYS } from '@/hooks/useRecordForm';

afterEach(() => { cleanup(); role.sees = true; });
const totals = { amount: 13.52, total: 14.06, cost: 18, margin: -4.48, margin_pc: -33.14 } as any;
const posted = { cost: 9.54, margin: 3.98, margin_pc: 29.44, complete: true, lines: { 7: { cost: 9.54, margin: 3.98 } } };
const unknown = { cost: null, margin: null, margin_pc: null, complete: true, lines: null };
const lines = [{ id: 7, quantity: { active: 2 }, totals: { amount: 13.52, cost: 18 } }];
const financials = (p?: any) => render(<FinancialsPanel modelName="invoice" totals={totals} posted={p} />).container.textContent ?? '';
const panel = (p?: any, selected: number[] = []) =>
  render(<MarginPanel lines={lines} selectedIds={new Set(selected)} isSellSide posted={p} />).container;

describe('Financials', () => {
  it('shows the posted cost and margin of a journalized invoice, and says so', () => {
    const said = financials(posted);
    expect(said).toContain('$9.54posted');
    expect(said).toContain('$3.98');
    expect(said).toContain('29.44%');
    expect(said).not.toMatch(/18\.00|4\.48/);
  });
  it('says when part of the cost is not posted yet', () => {
    expect(financials({ ...posted, complete: false })).toContain('$9.54posted so far');
  });
  it('says when the entry holds no cost at all', () => {
    expect(financials({ ...posted, cost: 0, margin: 13.52, margin_pc: 100 })).toContain('$0.00none posted');
  });
  it('leaves cost and margin blank, never 100%, when the lines had a cost and none of it is posted', () => {
    const said = financials(unknown);
    expect(said).toContain('Total Costnone posted');
    expect(said).toContain('Margin $Margin %--');
    expect(said).not.toMatch(/100|18\.00|0\.00%/);
  });
  it('shows the lines\' cost before it is journalized, as before', () => {
    const said = financials(null);
    expect(said).toContain('$18.00');
    expect(said).not.toContain('posted');
  });
  it('draws none of it for a role that views no cost', () => {
    role.sees = false;
    expect(financials(posted)).not.toMatch(/9\.54|3\.98|posted/);
  });
});

describe('the lines\' margin view', () => {
  it.each([[[]], [[7]]])('shows the posted cost by line and in the totals (selected: %j)', (selected) => {
    const c = panel(posted, selected as number[]);
    expect(c.querySelector('[data-col=cost]')?.textContent).toBe('$9.54');
    expect(c.querySelector('[data-col=margin]')?.textContent).toBe('$3.98');
    expect(c.textContent).toContain('cost, posted$9.54');
    expect(c.textContent).not.toContain('18.00');
  });
  it('gives the total and no cost by line when the ledger does not tell it by line', () => {
    const c = panel({ ...posted, lines: null });
    expect(c.querySelector('[data-col=cost]')?.textContent).toBe('');
    expect(c.textContent).toContain('cost, posted$9.54');
  });
  it.each([[[]], [[7]]])('is blank when the lines had a cost and none of it is posted (selected: %j)', (selected) => {
    const c = panel(unknown, selected as number[]);
    expect(c.querySelector('[data-col=cost]')?.textContent).toBe('');
    expect(c.querySelector('[data-col=margin]')?.textContent).toBe('—');
    expect(c.textContent).toMatch(/cost, none postedmarginmargin %$/);
  });
  it('shows the lines\' cost before it is journalized', () => {
    expect(panel(null).querySelector('[data-col=cost]')?.textContent).toBe('$18.00');
  });
});

it('is never sent back on a save', () => expect(DISPLAY_ONLY_KEYS).toContain('posted_cost'));
