import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';

const addCash = vi.fn();
const applyBalance = vi.fn();
vi.mock('../../models/cash/services/cashApi', () => ({
  addCash: (...a: any[]) => addCash(...a),
  applyBalance: (...a: any[]) => applyBalance(...a),
}));
vi.mock('@/api/wcapi', () => ({ getRecords: vi.fn().mockResolvedValue({ results: [] }) }));
vi.mock('react-redux', () => ({ useDispatch: () => vi.fn() }));
vi.mock('@/store/slices/toastSlice', () => ({ showToast: (x: any) => x }));
let role: string = 'admin';
vi.mock('@/store/hooks', () => ({ useAppSelector: (f: any) => f({ auth: { user: { role } } }) }));
vi.mock('../SpreedlyCardForm', () => ({
  default: (p: any) => <div>card form for invoice {p.invoiceId}: {p.amount}</div>,
}));

import { getRecords } from '@/api/wcapi';
import AddCashDialog from '../AddCashDialog';
import AddRelatedDialog from '@/apps/common/components/dialogs/AddRelatedDialog';

beforeEach(() => { addCash.mockReset(); applyBalance.mockReset(); role = 'admin'; });

describe('AddRelatedDialog', () => {
  it("shows the server's sentence when a save is refused and stays open", async () => {
    const onClose = vi.fn();
    render(<AddRelatedDialog isOpen title="Add" fields={[{ name: 'x', label: 'X', kind: 'text', required: true }]}
      initial={{ x: 'a' }} onClose={onClose}
      onSave={() => Promise.reject(new Error('Not fields of cash: bogus'))} />);
    fireEvent.click(screen.getByText('Save'));
    expect(await screen.findByText('Not fields of cash: bogus')).toBeTruthy();
    expect(onClose).not.toHaveBeenCalled();
  });

  it('keeps Save disabled until a required field is filled', () => {
    render(<AddRelatedDialog isOpen title="Add" fields={[{ name: 'x', label: 'X', kind: 'text', required: true }]}
      onClose={() => {}} onSave={() => Promise.resolve()} />);
    expect((screen.getByText('Save').closest('button') as HTMLButtonElement).disabled).toBe(true);
  });
});

describe('AddCashDialog', () => {
  // One command (Bill, 2026-10-25): the payment, its application and the write-off of what is
  // left stand or fall together on the server; the label names the amount written off.
  it('adds cash to an invoice and writes off the rest in the same command', async () => {
    addCash.mockResolvedValue({ applied: { state: 'applied' }, written_off: { amount: 5 } });
    const onDone = vi.fn();
    render(<AddCashDialog isOpen onClose={() => {}} model="invoice" id={7} balance={100} onDone={onDone} />);
    fireEvent.change(screen.getByLabelText('Amount received *'), { target: { value: '95' } });
    fireEvent.click(screen.getByLabelText('Write off what is left: $5.00'));
    fireEvent.click(screen.getByText('Add and apply'));
    await waitFor(() => expect(addCash).toHaveBeenCalledTimes(1));
    expect(addCash.mock.calls[0][0]).toBe('invoice');
    expect(addCash.mock.calls[0][1]).toBe(7);
    expect(addCash.mock.calls[0][2]).toMatchObject({ amount: 95, method: 'check', write_off_rest: true });
    expect(onDone).toHaveBeenCalled();
  });

  it('records a deposit on an order with no write-off offered', async () => {
    addCash.mockResolvedValue({ deposit: true });
    render(<AddCashDialog isOpen onClose={() => {}} model="order" id={3} balance={250} />);
    expect(screen.queryByLabelText(/Write off what is left/)).toBeNull();
    fireEvent.click(screen.getByText('Record deposit'));
    await waitFor(() => expect(addCash).toHaveBeenCalledWith('order', 3, expect.objectContaining({ amount: 250 })));
  });
});

describe('AddCashDialog guards (Fable review)', () => {
  // The server refuses the write-off with the payment; the dialog sends no second command.
  it('sends one command when the payment is refused', async () => {
    addCash.mockResolvedValue({ applied: { state: 'refused', reason: 'customers differ' } });
    render(<AddCashDialog isOpen onClose={() => {}} model="invoice" id={9} balance={100} />);
    fireEvent.change(screen.getByLabelText('Amount received *'), { target: { value: '40' } });
    fireEvent.click(screen.getByLabelText('Write off what is left: $60.00'));
    fireEvent.click(screen.getByText('Add and apply'));
    await waitFor(() => expect(addCash).toHaveBeenCalledTimes(1));
    expect(addCash.mock.calls[0][2]).toMatchObject({ write_off_rest: true });
  });

  it('offers no write-off on a receipt', () => {
    render(<AddCashDialog isOpen onClose={() => {}} model="receipt" id={2} balance={100} />);
    expect(screen.queryByLabelText(/Write off what is left/)).toBeNull();
  });
});

describe('Charge a card', () => {
  it('opens the card form on an invoice for the amount chosen', async () => {
    render(<AddCashDialog isOpen onClose={() => {}} model="invoice" id={7} balance={40} />);
    fireEvent.change(screen.getByLabelText('Amount to charge'), { target: { value: '25' } });
    fireEvent.click(screen.getByText('Charge a card'));
    expect(await screen.findByText('card form for invoice 7: 25')).toBeTruthy();
  });

  it.each([['accounting', true], ['admin', true], ['sales', true], ['warehouse', false], ['production', false],
    ['support', true], ['rep', false], ['agent', false]])('to %s it is offered: %s (Bill, 2026-12-28, Q813)', (who, offered) => {
    role = who;
    render(<AddCashDialog isOpen onClose={() => {}} model="invoice" id={7} balance={40} />);
    expect(!!screen.queryByText('Charge a card')).toBe(offered);
  });

  it('is not offered on an order or a receipt', () => {
    render(<AddCashDialog isOpen onClose={() => {}} model="receipt" id={7} balance={40} />);
    expect(screen.queryByText('Charge a card')).toBeNull();
  });
});

describe("A vendor's payment already made (Bill, 2026-12-20, Q417, Q422)", () => {
  it('is listed on the receipt and used for what is open', async () => {
    vi.mocked(getRecords).mockResolvedValueOnce({ results: [{ id: 12, ida: '12', method: 'check', available: 100 }] } as any);
    applyBalance.mockResolvedValue({});
    render(<AddCashDialog isOpen onClose={() => {}} model="receipt" id={2} balance={60} vendorId={5} />);
    expect(await screen.findByText('Or use a payment already made')).toBeTruthy();
    expect(screen.getByText(/\$100\.00 available/)).toBeTruthy();
    expect(vi.mocked(getRecords)).toHaveBeenCalledWith('cash', expect.objectContaining({ vendor_id: 5, type: 'cash-out', available__gt: 0 }));
    fireEvent.click(screen.getByText('Apply'));
    await waitFor(() => expect(applyBalance).toHaveBeenCalledWith('receipt', 2, { cash_id: 12, amount: 60 }));
  });
});

describe('A credit memo (Bill, 2026-12-20)', () => {
  it('is cleared by cash paid out: listed, and applied as a negative amount', async () => {
    vi.mocked(getRecords).mockResolvedValueOnce({ results: [{ id: 14, ida: '14', method: 'check', available: 80 }] } as any);
    applyBalance.mockResolvedValue({});
    render(<AddCashDialog isOpen onClose={() => {}} model="invoice" id={3} balance={-50} customerId={9} />);
    expect(await screen.findByText('Or use a payment already made')).toBeTruthy();
    expect(vi.mocked(getRecords)).toHaveBeenLastCalledWith('cash', expect.objectContaining({ customer_id: 9, type: 'cash-out', available__gt: 0 }));
    fireEvent.click(screen.getByText('Apply'));
    await waitFor(() => expect(applyBalance).toHaveBeenCalledWith('invoice', 3, { cash_id: 14, amount: -50 }));
  });

  it('offers the refund for what is open, as money out', async () => {
    addCash.mockResolvedValue({ applied: { state: 'applied' } });
    render(<AddCashDialog isOpen onClose={() => {}} model="invoice" id={3} balance={-50} />);
    fireEvent.click(screen.getByText('Add and apply'));
    await waitFor(() => expect(addCash).toHaveBeenCalledWith('invoice', 3, expect.objectContaining({ amount: -50 })));
    expect(screen.queryByText('Charge a card')).toBeNull();
  });

  it('lists every payment, not the first page of them', async () => {
    const some = (from: number, n: number) => Array.from({ length: n }, (_, i) => ({ id: from + i, ida: String(from + i), method: 'check', available: 1 }));
    vi.mocked(getRecords).mockResolvedValueOnce({ results: some(1, 1000), total: 1002 } as any)
      .mockResolvedValueOnce({ results: some(1001, 2), total: 1002 } as any);
    render(<AddCashDialog isOpen onClose={() => {}} model="invoice" id={3} balance={-50} customerId={9} />);
    await waitFor(() => expect(screen.getAllByText('Apply')).toHaveLength(1002));
    expect(vi.mocked(getRecords)).toHaveBeenLastCalledWith('cash', expect.objectContaining({ offset: 1000 }));
  }, 20000);

  it('says so when the payments already made cannot be read', async () => {
    vi.mocked(getRecords).mockRejectedValueOnce(new Error('Server error 500'));
    render(<AddCashDialog isOpen onClose={() => {}} model="invoice" id={3} balance={-50} customerId={9} />);
    expect((await screen.findByRole('alert')).textContent).toContain('none are listed: Server error 500');
  });
});

// One word for one control (2026-12-29): the toolbar button that opens this dialog reads "Enter Cash"
// (DetailToolbar), and the dialog was titled "Add cash".
describe('the dialog is named as the button that opens it', () => {
  it('an invoice: titled Enter Cash, saved with Add and apply', async () => {
    const toolbar = (await import('@/components/common/DetailToolbar?raw')).default as string;
    expect(toolbar).toMatch(/>\s*Enter Cash\s*<\/button>/);
    render(<AddCashDialog isOpen onClose={() => {}} model="invoice" id={3} balance={50} customerId={9} />);
    expect(screen.getByRole('heading', { name: 'Enter Cash' })).toBeTruthy();
    expect(screen.queryByText('Add cash')).toBeNull();
    expect(screen.getByText('Add and apply')).toBeTruthy();
  });
});

// Live test 2026-12-31: a payment entered on 12/31 was stored as midnight UTC and read 12/30.
describe('The date of a payment is the day the person is in', () => {
  const zone = process.env.TZ;
  beforeEach(() => {
    process.env.TZ = 'America/Chicago';
    vi.useFakeTimers({ toFake: ['Date'], now: new Date('2027-01-01T02:30:00Z') });     // 8:30 PM on 12/31 in Chicago
    addCash.mockResolvedValue({ applied: { state: 'applied' } });
  });
  afterEach(() => { vi.useRealTimers(); if (zone === undefined) delete process.env.TZ; else process.env.TZ = zone; });

  it.each([['invoice', 100, 'Add and apply'], ['invoice', -50, 'Add and apply'], ['order', 100, 'Record deposit'], ['receipt', 100, 'Add and apply']] as const)(
    'on an %s of %s it is today, sent as 23:59 local', async (model, balance, button) => {
      render(<AddCashDialog isOpen onClose={() => {}} model={model} id={7} balance={balance} />);
      expect((screen.getByLabelText('Date') as HTMLInputElement).value).toBe('2026-12-31');
      fireEvent.click(screen.getByText(button));
      await waitFor(() => expect(addCash).toHaveBeenCalledTimes(1));
      expect(addCash.mock.calls[0][2].date).toBe('2027-01-01T05:59:59.999Z');
    });

  it('a day picked by hand is that day', async () => {
    render(<AddCashDialog isOpen onClose={() => {}} model="invoice" id={7} balance={100} />);
    fireEvent.change(screen.getByLabelText('Date'), { target: { value: '2026-12-01' } });
    fireEvent.click(screen.getByText('Add and apply'));
    await waitFor(() => expect(addCash).toHaveBeenCalledTimes(1));
    expect(addCash.mock.calls[0][2].date).toBe('2026-12-02T05:59:59.999Z');
  });
});
