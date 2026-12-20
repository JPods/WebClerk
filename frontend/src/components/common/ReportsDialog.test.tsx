/** The Reports dialog on a list prints what is picked, and says so when it cannot (2026-12-20). */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';

const { print, toast, record, reports } = vi.hoisted(() => ({
  print: vi.fn(), toast: vi.fn(), record: vi.fn(), reports: { rows: [] as any[] } }));
vi.mock('react-redux', () => ({ useDispatch: () => (a: any) => toast(a.payload.message) }));
vi.mock('@/components/print/UniversalPrint', () => ({ openUniversalPrint: print,
  isAgingReport: (layout: any) => layout.model === 'customer' }));
vi.mock('@/components/print/PrintLayoutDesigner', () => ({ default: () => null }));
vi.mock('./TokenBuilder', () => ({ default: () => null }));
vi.mock('@/api/wcapi', () => ({
  getRecords: async () => ({ results: reports.rows }), getRecord: record,
  saveRecord: vi.fn(), createRecord: vi.fn(), getFormLibrary: vi.fn(), checkoutForm: vi.fn(),
  submitFormToLibrary: vi.fn(), restoreFormFromLibrary: vi.fn(),
}));
import ReportsDialog from './ReportsDialog';

const report = (name: string, types: string[]) => ({ id: 1, name, output_type: 'print',
  config: { form: { model: 'cash', sections: types.map((type) => ({ type })) } } });
const list = [{ id: 1 }, { id: 2 }];
const us = { name: 'Us' };
const run = async (row: any, props: object = {}) => {
  reports.rows = [row];
  render(<ReportsDialog open model="cash" context="list" selectedId={null} listRecords={list} listTotal={2}
    companyInfo={us} theme={{} as any} fontSize={13} onClose={() => {}} onExecuteReport={() => false} {...props} />);
  const found = await screen.findByText(row.name);
  await act(async () => { fireEvent.doubleClick(found); });
};
beforeEach(() => { Element.prototype.scrollIntoView = () => {}; print.mockReset().mockResolvedValue(undefined); toast.mockReset(); record.mockReset().mockResolvedValue({ record: { id: 2 } }); });
afterEach(cleanup);

describe('a print report run from a list', () => {
  it('with a table prints the list', async () => {
    await run(report('Cash Journal', ['data_table']), { selectedId: 2, context: 'detail' });
    expect(print.mock.calls[0].slice(0, 2)).toEqual([{ rows: list }, us]);
    expect(toast).not.toHaveBeenCalled();
  });
  it('says when the list holds more than the page printed', async () => {
    await run(report('Cash Journal', ['data_table']), { listTotal: 48 });
    expect(toast).toHaveBeenCalledWith('Cash Journal printed the 2 records on this page, of 48');
  });
  it('the Aging Report of an unfiltered list is every customer, not the page', async () => {
    const aging = { ...report('Aging Report', ['data_table']),
      config: { form: { model: 'customer', sections: [{ type: 'data_table' }] } } };
    await run(aging, { listTotal: 48, listWhole: true });
    expect(print.mock.calls[0][0]).toEqual({ whole: true });
    expect(toast).not.toHaveBeenCalled();
    cleanup(); print.mockClear();
    await run(aging, { listTotal: 48 });
    expect(print.mock.calls[0][0]).toEqual({ rows: list });
  });
  it('a document prints the selected record, its own table or not', async () => {
    await run(report('Receipt', ['address_blocks', 'data_table']), { selectedId: 2, context: 'detail' });
    expect(record).toHaveBeenCalledWith('cash', 2);
    expect(print.mock.calls[0][0]).toEqual({ id: 2 });
  });
  it('a document with nothing selected asks for a record', async () => {
    await run(report('Receipt', ['address_blocks']));
    expect(print).not.toHaveBeenCalled();
    expect(toast).toHaveBeenCalledWith('Receipt prints one cash: select one in the list first');
  });
  it('a failure is shown', async () => {
    record.mockRejectedValue(new Error('no such cash'));
    await run(report('Receipt', ['address_blocks']), { selectedId: 2 });
    expect(toast).toHaveBeenCalledWith('Receipt did not print: no such cash');
  });
  it('a report the page runs itself is left to it', async () => {
    await run(report('Find Duplicates', ['data_table']), { onExecuteReport: () => true });
    expect(print).not.toHaveBeenCalled();
  });
});
