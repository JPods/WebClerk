import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';

const data: Record<string, any[]> = {};
const getRecords = vi.fn((model: string, ..._rest: any[]) => Promise.resolve({ results: data[model] || [] }));
const newRecord = vi.fn();
const saveRecord = vi.fn();
vi.mock('../../../api/wcapi', () => ({
  getRecords: (m: string, ...a: any[]) => getRecords(m, ...a),
  getRecord: vi.fn().mockResolvedValue({ record: { id: 5, version: 1, name_first: 'Ann' } }),
  newRecord: (...a: any[]) => newRecord(...a),
  saveRecord: (...a: any[]) => saveRecord(...a),
  refusedFrom: (e: any, fallback: string) => ({ message: e?.message || fallback }),
}));
const company = { name: 'JPods LLC', phone: '612.414.4211', email: 'info@jpods.com',
  pay_to: { name: 'JPods LLC', address_full: '3939 E 60th PL, Tulsa, OK 74135',
            address: { street1: '3939 E 60th PL', city: 'Tulsa', state: 'OK', zip: '74135' } } };
vi.mock('../../../store/hooks', () => ({ useAppSelector: (f: any) => f({ auth: { user: { id: 5 } }, company: { company } }) }));
let environmentKey = 'env-key';
vi.mock('../../../apps/transactions/models/cash/services/cashApi', () => ({
  fetchGatewayConfig: () => Promise.resolve({ environment_key: environmentKey }),
}));
vi.mock('../../../apps/transactions/components/SpreedlyCardForm', () => ({
  default: (p: any) => <div>card form for invoice {p.invoiceId}: {p.amount}</div>,
}));

import CustomerConsole from '../CustomerConsole';

beforeEach(() => {
  for (const k of Object.keys(data)) delete data[k];
  getRecords.mockClear();
  getRecords.mockImplementation((model: string) => Promise.resolve({ results: data[model] || [] }));
  newRecord.mockReset(); saveRecord.mockReset(); environmentKey = 'env-key';
});

describe('CustomerConsole', () => {
  it('opens on their balance, orders and open requests', async () => {
    data.invoice = [{ id: 1, ida: '1001-inv', totals: { total: 50, balance: 30 } }];
    data.action = [{ id: 2, status: 'open' }, { id: 3, status: 'complete' }];
    render(<CustomerConsole />);
    expect(await screen.findByText('$30.00')).toBeTruthy();
    expect(screen.getByText('of 3')).toBeTruthy();
  });

  it('Pay opens a dialog: check instructions, and card once a gateway is set up', async () => {
    data.invoice = [{ id: 9, ida: '1009-inv', totals: { total: 80, balance: 80 } }];
    render(<CustomerConsole />);
    fireEvent.click(screen.getByText('Invoices'));
    fireEvent.click(await screen.findByText('Pay'));
    await waitFor(() => expect((screen.getByLabelText('Pay by') as HTMLSelectElement).value).toBe('card'));
    expect(screen.getByText('card form for invoice 9: 80')).toBeTruthy();
    fireEvent.change(screen.getByLabelText('Pay by'), { target: { value: 'check' } });
    expect(screen.getByText('3939 E 60th PL', { exact: false })).toBeTruthy();
    expect(screen.getByText(/612.414.4211/)).toBeTruthy();
  });

  it('offers card grayed out until a card gateway is set up', async () => {
    environmentKey = '';
    data.invoice = [{ id: 9, ida: '1009-inv', totals: { total: 80, balance: 80 } }];
    render(<CustomerConsole />);
    fireEvent.click(screen.getByText('Invoices'));
    fireEvent.click(await screen.findByText('Pay'));
    const select = screen.getByLabelText('Pay by') as HTMLSelectElement;
    expect(select.value).toBe('check');
    expect((screen.getByText('Card (not set up yet)') as HTMLOptionElement).disabled).toBe(true);
    expect(screen.queryByText(/card form/)).toBeNull();
  });

  it('sends a support request as a new action with its text', async () => {
    // as the door answers a customer: the version on the answer, the record without it
    newRecord.mockResolvedValue({ id: 44, version: 1, record: { id: 44 } });
    saveRecord.mockResolvedValue({});
    render(<CustomerConsole />);
    fireEvent.click(screen.getByText('Support'));
    fireEvent.change(await screen.findByPlaceholderText(/What do you need/), { target: { value: 'Late shipment' } });
    fireEvent.click(screen.getByText('Send request'));
    await waitFor(() => expect(saveRecord).toHaveBeenCalled());
    expect(newRecord).toHaveBeenCalledWith('action');
    expect(saveRecord.mock.calls[0]).toEqual(['action', { id: 44, version: 1, description: { en: 'Late shipment' } }]);
  });

  it('offers no new request when three are open', async () => {
    data.action = [{ id: 1, status: 'open' }, { id: 2, status: 'open' }, { id: 3, status: 'active' }];
    render(<CustomerConsole />);
    fireEvent.click(screen.getByText('Support'));
    expect(await screen.findByText(/most at one time/)).toBeTruthy();
    expect(screen.queryByText('Send request')).toBeNull();
  });

  it("shows the server's sentence when an order is refused", async () => {
    data.item = [{ id: 7, ida: 'W-1', name: 'Widget', price: { retail: 12.5 } }];
    newRecord.mockResolvedValue({ id: 70, version: 1, record: { id: 70 } });
    saveRecord.mockRejectedValue(new Error('Item 7 is not in your catalog.'));
    render(<CustomerConsole />);
    fireEvent.click(within(screen.getByRole('navigation')).getByText('Place an order'));
    fireEvent.click(await screen.findByText('Add'));
    fireEvent.click(screen.getByText('Place order'));
    expect(await screen.findByText('Item 7 is not in your catalog.')).toBeTruthy();
    expect(saveRecord.mock.calls[0][1].lines).toEqual([{ item: { item_id: 7 }, quantity: { active: 1 } }]);
    expect(saveRecord.mock.calls[0][1].version).toBe(1);
  });

  // A missing amount is missing: never $0.00, never "Paid" (the console called $3,595.40 owed "Paid").
  it('shows no amount and no "Paid" for an invoice whose amounts did not come', async () => {
    data.invoice = [{ id: 1, ida: '1001-inv' }, { id: 2, ida: '1002-inv', totals: { total: 50, balance: 30 } }];
    data.order = [{ id: 3, ida: '1003-so' }];
    data.quote = [{ id: 4, ida: '1004-qt', totals: {} }];
    const { container } = render(<CustomerConsole />);
    expect(await screen.findByText('1003-so')).toBeTruthy();
    expect(screen.getByText('Balance due').parentElement?.textContent).toContain('Not available');
    expect(screen.getByText('1003-so').closest('tr')?.textContent).not.toMatch(/\d\.\d\d/);
    expect(screen.getByText('1004-qt').closest('tr')?.textContent).not.toMatch(/\d\.\d\d/);
    fireEvent.click(screen.getByText('Invoices'));
    const row = (await screen.findByText('1001-inv')).closest('tr') as HTMLElement;
    expect(row.textContent).not.toMatch(/Paid|\$/);
    expect(within(row).queryByText('Pay')).toBeNull();
    expect(screen.getByText('1002-inv').closest('tr')?.textContent).toContain('$30.00');
    expect(container.textContent).not.toContain('$0.00');
  });

  it('shows what is owed, and "Paid" only where the balance came as 0', async () => {
    data.invoice = [{ id: 1, ida: '1001-inv', totals: { total: 50, balance: 0 } },
                    { id: 2, ida: '1002-inv', totals: { total: 80, balance: 80 } }];
    render(<CustomerConsole />);
    expect((await screen.findByText('Balance due')).parentElement?.textContent).toContain('$80.00');
    fireEvent.click(screen.getByText('Invoices'));
    const row = (await screen.findByText('1001-inv')).closest('tr') as HTMLElement;
    expect(row.textContent).toContain('$0.00');
    expect(within(row).getByText('Paid')).toBeTruthy();
  });

  it('says so when the balance is of the latest invoices only', async () => {
    getRecords.mockImplementation((model: string) => Promise.resolve(
      model === 'invoice' ? { results: [{ id: 1, ida: '1', totals: { total: 5, balance: 5 } }], total: 70 } : { results: [] }) as any);
    render(<CustomerConsole />);
    expect(await screen.findByText('on the latest 1 of 70 invoices')).toBeTruthy();
  });

  it('estimates nothing for an item with no price', async () => {
    data.item = [{ id: 7, ida: 'W-1', name: 'Widget' }];
    render(<CustomerConsole />);
    fireEvent.click(within(screen.getByRole('navigation')).getByText('Place an order'));
    fireEvent.click(await screen.findByText('Add'));
    expect(screen.getByText('Estimate: price on request')).toBeTruthy();
  });

  it('Packages lists where their goods are, dates as the local day, and nothing the server holds back', async () => {
    const shipped = new Date(2026, 11, 26, 23, 59, 59, 999).getTime();      // the 26th here, whatever the UTC day
    data.package = [
      { id: 1, ida: '1002-so-b1', kind: 'box', carrier: 'UPS', service: 'Ground', tracking: '1Z999', dt_shipped: shipped, dt_delivered: 0,
        // Never sent to a customer; were one to arrive, the list still shows none of it.
        costs: { freight: 41.17 }, insurance: { insured_value: 777 }, contents: { items: [{ ida: 'BOLT' }] }, status: 'shipped' },
      { id: 2, ida: '1002-so-b2', kind: 'tube', carrier: 'Acme', tracking: 'https://track.example.com/T2', dt_shipped: shipped, dt_delivered: shipped },
      { id: 3, ida: '1002-so-b3', kind: 'box', tracking: 'javascript:alert(1)' },
    ];
    render(<CustomerConsole />);
    fireEvent.click(screen.getByText('Packages'));
    const table = (await screen.findByText('1002-so-b1')).closest('table')!;
    expect(getRecords).toHaveBeenCalledWith('package', { limit: 200, sort: '-dt_shipped' });
    expect([...table.querySelectorAll('th')].map((th) => th.textContent)).toEqual(['Package', 'Kind', 'Carrier', 'Service', 'Tracking', 'Shipped', 'Delivered']);
    const cells = [...table.querySelectorAll('tbody tr')].map((tr) => [...tr.querySelectorAll('td')].map((td) => td.textContent));
    expect(cells[0].slice(0, 5)).toEqual(['1002-so-b1', 'box', 'UPS', 'Ground', '1Z999']);
    expect(cells[0][5]).toMatch(/26/);
    expect(cells[0][5]).toBe(cells[1][6]);
    expect(cells[0][6]).toBe('');
    for (const hidden of ['41.17', '777', 'BOLT', 'shipped']) expect(table.textContent).not.toContain(hidden);
    const links = [...table.querySelectorAll('a')];
    expect(links.map((a) => [a.getAttribute('href'), a.target, a.rel])).toEqual([['https://track.example.com/T2', '_blank', 'noopener noreferrer']]);
    expect(table.querySelector('[style]')).toBeNull();
  });

  it('Packages says so when there are none yet', async () => {
    render(<CustomerConsole />);
    fireEvent.click(screen.getByText('Packages'));
    expect(await screen.findByText('No packages yet.')).toBeTruthy();
  });
});
