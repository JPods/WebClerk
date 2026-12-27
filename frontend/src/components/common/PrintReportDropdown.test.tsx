/** The Report menu says why it is empty: a refused read read as "No print reports for order". */
import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';

const { getRecords } = vi.hoisted(() => ({ getRecords: vi.fn() }));
vi.mock('@/api/wcapi', () => ({ getRecords }));
import PrintReportDropdown from './PrintReportDropdown';

afterEach(cleanup);
const open = () => { render(<PrintReportDropdown modelKey="order" />); fireEvent.click(screen.getByTitle('Print / Reports')); };

it('a refusal is shown in the server\'s words', async () => {
  getRecords.mockRejectedValue({ response: { data: { message: 'Your role does not view report records.' } }, message: 'Request failed' });
  open();
  expect(await screen.findByText('Your role does not view report records.')).toBeTruthy();
});
it('none to print says whose none it is', async () => {
  getRecords.mockResolvedValue({ results: [] });
  open();
  expect(await screen.findByText('No order reports your role may print')).toBeTruthy();
});
it('the reports the server lists are offered', async () => {
  getRecords.mockResolvedValue({ results: [{ id: 1, name: 'Order Confirmation', output_type: 'print', category: 'customer-facing' }] });
  open();
  expect(await screen.findByText('Order Confirmation')).toBeTruthy();
});
