import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';

const get = vi.fn();
const callCommand = vi.fn();
vi.mock('@/api/axios', () => ({ default: { get: (...a: unknown[]) => get(...a) } }));
vi.mock('@/components/common/WorkflowSelect', () => ({ callCommand: (...a: unknown[]) => callCommand(...a) }));

import LineSerialsDialog, {
  parseSerials, duplicateSerials, invoiceSerialsBody, receiptSerialsBody,
  heldByInvoiceLine, heldByReceiptLine, serialsNotYet, isSerialDocument,
} from '../LineSerialsDialog';

const listed = (results: unknown[]) => ({ data: { data: { results, total: results.length } } });

describe("a line's serial numbers: the quantity is their count (Bill, 2026-12-05)", () => {
  beforeEach(() => { get.mockReset(); callCommand.mockReset(); });

  it('parts pasted numbers on lines, commas and tabs, and names the ones entered twice', () => {
    expect(parseSerials(' SN-1\nSN-2,SN-3\tSN-4\r\n\n SN 5 ')).toEqual(['SN-1', 'SN-2', 'SN-3', 'SN-4', 'SN 5']);
    expect(duplicateSerials(['A', 'B', 'A', 'A', 'C', 'B'])).toEqual(['A', 'B']);
    expect(duplicateSerials(['A', 'B'])).toEqual([]);
  });

  it('sends the whole list', () => {
    expect(invoiceSerialsBody(new Set([9, 3]))).toEqual({ serial_ids: [3, 9] });
    expect(invoiceSerialsBody([])).toEqual({ serial_ids: [] });
    expect(receiptSerialsBody('R-1\nR-2')).toEqual({ serial_idas: ['R-1', 'R-2'] });
  });

  it('knows the units a line holds', () => {
    const units = [
      { id: 1, serial_ida: 'A', status: 'issued', config: { sales_line_ref: 7 } },
      { id: 2, serial_ida: 'B', status: 'issued', config: { sales_line_ref: 8 } },
      { id: 3, serial_ida: 'C', status: 'received', refs: { source: { receipt_line_id: 7 } } },
    ];
    expect(heldByInvoiceLine(units, 7).map((u) => u.id)).toEqual([1]);
    expect(heldByReceiptLine(units, 7).map((u) => u.id)).toEqual([3]);
  });

  it('opens only for a saved line on a saved invoice or receipt', () => {
    expect(isSerialDocument('invoice') && isSerialDocument('receipt')).toBe(true);
    expect(isSerialDocument('order')).toBe(false);
    expect(serialsNotYet('invoice', 12, false)).toBeNull();
    expect(serialsNotYet('invoice', -1733500000000, false)).toBe("Save the invoice first; then choose this line's serial numbers");
    expect(serialsNotYet('receipt', 12, true)).toBe("Save the receipt first; then choose this line's serial numbers");
  });

  it('invoice: ticks units in stock and the ones held, counts them, and saves the whole list', async () => {
    get.mockImplementation((_url: string, cfg: any) => Promise.resolve(listed(({
      available: [{ id: 1, serial_ida: 'SN-1', status: 'available' }, { id: 2, serial_ida: 'SN-2', status: 'available' }],
      received: [],
      issued: [{ id: 3, serial_ida: 'SN-3', status: 'issued', config: { sales_line_ref: 7 } },
               { id: 4, serial_ida: 'SN-4', status: 'issued', config: { sales_line_ref: 99 } }],
    } as Record<string, unknown[]>)[cfg.params.status])));
    const answer = { line_id: 7, quantity: 2, serials: [{ id: 1, serial_ida: 'SN-1', status: 'issued' }, { id: 3, serial_ida: 'SN-3', status: 'issued' }] };
    callCommand.mockResolvedValue(answer);
    const onSaved = vi.fn();
    render(<LineSerialsDialog mode="invoice" lineId={7} itemId={5} itemCode="W-1" onCancel={() => {}} onSaved={onSaved} />);
    await screen.findByText('SN-1');
    expect(get).toHaveBeenCalledWith('/wcapi/products/items/5/serials/', { params: { status: 'available' } });
    expect(screen.queryByText('SN-4')).toBeNull();
    expect(screen.getByText('1 chosen: quantity will be 1')).toBeTruthy();
    fireEvent.click(screen.getByLabelText(/SN-1/));
    expect(screen.getByText('2 chosen: quantity will be 2')).toBeTruthy();
    fireEvent.click(screen.getByText('Save'));
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith(answer));
    expect(callCommand).toHaveBeenCalledWith('invoice_line', 7, 'serials', { serial_ids: [1, 3] });
  });

  it("receipt: pre-fills the line's numbers, flags a duplicate, and shows a refusal without closing", async () => {
    get.mockResolvedValue(listed([
      { id: 1, serial_ida: 'R-1', status: 'received', refs: { source: { receipt_line_id: 4 } } },
      { id: 2, serial_ida: 'X-9', status: 'available', refs: { source: { receipt_line_id: 5 } } },
    ]));
    callCommand.mockRejectedValue({ response: { status: 409, data: { message: 'Give the line a warehouse first.', error: { code: 'line_not_ready' } } } });
    const onSaved = vi.fn();
    render(<LineSerialsDialog mode="receipt" lineId={4} itemId={5} itemCode="W-1" onCancel={() => {}} onSaved={onSaved} />);
    const box = await screen.findByDisplayValue('R-1') as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: 'R-1\nR-2\nR-1' } });
    expect(screen.getByText('In the list twice: R-1')).toBeTruthy();
    expect((screen.getByText('Save') as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(box, { target: { value: 'R-1\nR-2' } });
    expect(screen.getByText('2 entered: quantity will be 2')).toBeTruthy();
    fireEvent.click(screen.getByText('Save'));
    await screen.findByText('Give the line a warehouse first.');
    expect(callCommand).toHaveBeenCalledWith('receipt_line', 4, 'serials', { serial_idas: ['R-1', 'R-2'] });
    expect(onSaved).not.toHaveBeenCalled();
    expect(screen.getByRole('dialog')).toBeTruthy();
  });
});
