/** Cost and margin are drawn for a role that views them on the document, and for no other: a rep was
 *  shown cost $0.00 and margin -- in place of what was withheld (Q571, 2026-12-26). */
import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';

const { fields } = vi.hoisted(() => ({ fields: { seen: [] as string[] } }));
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({ canViewField: (_m: string, f: string) => fields.seen.includes(f) }) }));
vi.mock('@/apps/common/components/CollapsiblePanel', () => ({ usePanelFrame: () => {} }));
import FinancialsPanel from './FinancialsPanel';

afterEach(cleanup);

it('a rep is shown the totals and no margin block', () => {
  fields.seen = ['totals.total'];
  render(<FinancialsPanel modelName="order" totals={{ total: 381.7 } as any} />);
  expect(screen.getByText('Total')).toBeTruthy();
  expect(screen.queryByText(/margin/i)).toBeNull();
  expect(screen.queryByText('Total Cost')).toBeNull();
});

it('an employee is shown both', () => {
  fields.seen = ['totals.total', 'totals.cost', 'totals.margin'];
  render(<FinancialsPanel modelName="order" totals={{ total: 381.7, cost: 229.02, margin: 152.68, margin_pc: 40 } as any} />);
  expect(screen.getByText('Margin Analysis')).toBeTruthy();
  expect(screen.getByText(/229\.02/)).toBeTruthy();
});
