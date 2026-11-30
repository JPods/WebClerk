import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import OrderOpenLinesDialog, { secondConfirm, type OpenLines } from '../OrderOpenLinesDialog';

const found: OpenLines = {
  open_line_count: 2, value: 62, currency: 'USD', completing_does: 'Each open line is canceled.',
  open_lines: [
    { line_id: 11, line_number: 1, item: 'W-1', active: 5, invoiced: 0, remaining: 5, value: 50, packed: 0, backorders: [{ id: 7, qty_remaining: 5 }] },
    { line_id: 12, line_number: 2, item: 'G-1', active: 3, invoiced: 0, remaining: 3, value: 12, packed: 3, backorders: [] },
  ],
  packed_not_shipped: [] as any, made_from_left_open: [{ model: 'purchase', id: 4, ida: 'PO-4', status: 'released' }],
};
found.packed_not_shipped = [found.open_lines[1]];

describe('order~complete two-level confirmation (Bill, 2026-11-29; quantities 2026-11-30)', () => {
  it('names the packed goods, the documents left open, then states count and value before sending the count', () => {
    const onConfirm = vi.fn();
    render(<OrderOpenLinesDialog found={found} onCancel={() => {}} onConfirm={onConfirm} />);
    expect(screen.getByRole('alert').textContent).toContain('already in a box');
    expect(screen.getByText(/purchase PO-4/)).toBeTruthy();
    fireEvent.click(screen.getByText(/Cancel the remaining and complete/));
    expect(screen.getByText(secondConfirm(found))).toBeTruthy();
    expect(secondConfirm(found)).toContain('2 open line(s), 62.00 USD');
    expect(secondConfirm(found)).toContain('becomes what was invoiced');
    fireEvent.click(screen.getByText('Complete 2 line(s) and the order'));
    expect(onConfirm).toHaveBeenCalledWith(2);
  });
});
