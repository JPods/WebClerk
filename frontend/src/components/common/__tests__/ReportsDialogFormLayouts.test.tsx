/** A record form's layout is no report: the Reports window does not list it, and lists every other screen report. */
import { expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

const rows = [
  { id: 1, name: 'Invoice Form', output_type: 'screen', category: 'form', sort_order: 0, config: { rows: [{ cols: 1, fields: ['ida'] }] } },
  { id: 2, name: 'Journalize invoices', output_type: 'screen', category: 'function', sort_order: 6, config: { screen_url: '/journalize/invoice' } },
  { id: 3, name: 'Our own screen', output_type: 'screen', category: 'form', sort_order: 7, config: { rows: [], screen_url: '/custom/Ours' } },
  { id: 4, name: 'Invoice', output_type: 'print', category: 'form', sort_order: 1, config: {} },
];
vi.mock('react-redux', async (real) => ({ ...(await real<object>()), useDispatch: () => vi.fn() }));
vi.mock('@/api/wcapi', async (real) => ({ ...(await real<object>()), getRecords: async () => ({ results: rows }) }));
import ReportsDialog from '../ReportsDialog';

Element.prototype.scrollIntoView = vi.fn();

it('lists the reports and not the form', async () => {
  render(<ReportsDialog open model="invoice" context="list" selectedId={null} theme={{} as any} fontSize={12} onClose={() => {}} />);
  for (const name of ['Journalize invoices', 'Our own screen', 'Invoice']) expect(await screen.findByText(name)).toBeTruthy();
  expect(screen.queryByText('Invoice Form')).toBeNull();
});
