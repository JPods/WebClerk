// @vitest-environment jsdom
// The panels total the lines the grid has selected: the grid names a line by its id (L2a-061).
import { expect, it, vi } from 'vitest';
import { render } from '@testing-library/react';

vi.mock('@/apps/common/components/panels/DbColumns', () => ({
  DbColumns: ({ data, dimmed }: any) => <ul>{data.map((r: any, i: number) => <li key={i} data-dimmed={dimmed(r)} />)}</ul>,
}));

import MarginPanel from '../MarginPanel';
import CommissionPanel from '../CommissionPanel';

// One line's id is the other's line_number.
const rep = { rep_id: 1, name: 'Kim', rate_pct: 5, effective_rate: 5 };
const lines = [
  { id: 20, line_number: 10, totals: { amount: 100, cost: 60 }, commission: { reps: [{ ...rep, amount: 5 }], total: 5 } },
  { id: 31, line_number: 20, totals: { amount: 7, cost: 1 }, commission: { reps: [{ ...rep, amount: 1 }], total: 1 } },
];

it.each([['margin', MarginPanel], ['commission', CommissionPanel]] as [string, any][])('the %s panel totals the selected line', (_name, Panel) => {
  const { container } = render(<Panel lines={lines} selectedIds={new Set([20])} isSellSide />);
  expect(container.textContent).toContain('Totals for 1 selected line.');
  expect(container.textContent).toContain('$100.00');
  expect(container.textContent).not.toContain('$7.00');
  expect([...container.querySelectorAll('li')].map((li) => li.dataset.dimmed)).toEqual(['false', 'true']);
});
