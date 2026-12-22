import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';

const post = vi.fn();
vi.mock('@/api/axios', () => ({ default: { post: (...a: any[]) => post(...a) } }));
vi.mock('@/api/wcapi', () => ({
  recordPath: (m: string, id: number) => `/wcapi/${m}/${id}/`,
  refusedFrom: (_e: any, otherwise: string) => ({ message: otherwise }),
  getTimeBillingItems: () => Promise.resolve([{ id: 3, name: 'Senior', uom: 'HR' }, { id: 4, name: 'Mileage', uom: 'MI' }]),
}));
import InvoiceTimeDialog, { byProject } from './InvoiceTimeDialog';

const row = (id: number, hours: number, project: string, item_id: number | null, order = '') => ({
  id, hours, project, item_id, item: item_id ? 'Senior' : '', dt_begin: 0, rate: 0, notes: '', person: 'Steve', project_id: 1, action: '',
  source: 'typed' as const, order_line: order ? 7 : null, order, destination: (order ? 'order' : '') as 'order' | '' });
afterEach(cleanup);

describe('Add Time on an invoice', () => {
  it('groups the waiting hours by order or project, those with neither last', () => {
    expect(byProject([row(1, 1, '', 3), row(2, 1, 'Creek', 3), row(3, 1, 'Bank', 3), row(4, 1, 'Creek', 3, '1005-so')]).map((g) => g.project))
      .toEqual(['Bank', 'Creek', 'Order 1005-so', '']);
  });

  it('sends the ticked hours, and asks what hours with no item are sold as', async () => {
    post.mockResolvedValue({ data: { data: { result: { entries: [row(1, 2, 'Creek', 3), row(2, 1.5, 'Bank', null)] } } } });
    const onAdd = vi.fn();
    render(<InvoiceTimeDialog invoiceId={9} onCancel={() => {}} onAdd={onAdd} />);
    const add = screen.getByText('Add to the invoice') as HTMLButtonElement;
    fireEvent.click((await screen.findByText('Creek')).closest('label')!.querySelector('input')!);
    fireEvent.click(add);
    expect(onAdd).toHaveBeenLastCalledWith({ entries: [1] });
    fireEvent.click(screen.getByText('Bank').closest('label')!.querySelector('input')!);
    expect(add.disabled).toBe(true);
    expect(screen.queryByText('Mileage')).toBeNull();            // not sold by the hour
    fireEvent.change(screen.getByLabelText('Sold as'), { target: { value: '3' } });
    fireEvent.click(add);
    expect(onAdd).toHaveBeenLastCalledWith({ entries: [1, 2], item: 3 });
  });

  it('says so when the hours cannot be read', async () => {
    post.mockRejectedValue(new Error('down'));
    render(<InvoiceTimeDialog invoiceId={9} onCancel={() => {}} onAdd={() => {}} />);
    expect((await screen.findByRole('alert')).textContent).toBe('Could not read the waiting hours.');
  });
});
