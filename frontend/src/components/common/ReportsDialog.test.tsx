/** The Reports dialog on a list prints what is picked, and says so when it cannot (2026-12-20). */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';

const { print, toast, record, reports, fetched } = vi.hoisted(() => ({
  print: vi.fn(), toast: vi.fn(), record: vi.fn(), reports: { rows: [] as any[] }, fetched: vi.fn() }));
vi.mock('@/api/axios', () => ({ default: { get: fetched } }));
vi.mock('react-redux', () => ({ useDispatch: () => (a: any) => toast(a.payload.message) }));
vi.mock('@/components/print/UniversalPrint', () => ({ openUniversalPrint: print }));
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
const readList = async () => ({ rows: list, scope: '', whole: true, omit: [] });
const us = { name: 'Us' };
const run = async (row: any, props: object = {}) => {
  reports.rows = [row];
  render(<ReportsDialog open model="cash" context="list" selectedId={null} listRecords={list} readList={readList}
    companyInfo={us} theme={{} as any} fontSize={13} onClose={() => {}} onExecuteReport={() => false} {...props} />);
  const found = await screen.findByText(row.name);
  await act(async () => { fireEvent.doubleClick(found); });
};
beforeEach(() => { Element.prototype.scrollIntoView = () => {}; print.mockReset().mockResolvedValue(undefined); toast.mockReset(); record.mockReset().mockResolvedValue({ record: { id: 2 } }); });
afterEach(cleanup);

describe('a print report run from a list', () => {
  it('with a table prints the list', async () => {
    await run(report('Cash Journal', ['data_table']), { selectedId: 2, context: 'detail' });
    expect(print.mock.calls[0].slice(0, 2)).toEqual([readList, us]);
    expect(toast).not.toHaveBeenCalled();
  });
  it('with no list to read says so', async () => {
    await run(report('Cash Journal', ['data_table']), { readList: undefined });
    expect(print).not.toHaveBeenCalled();
    expect(toast).toHaveBeenCalledWith('Cash Journal prints a list: run it from one');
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

describe('a report the server draws', () => {
  const drawn = { id: 9, name: 'Balance Check', output_type: 'print', config: { template: 'balance_check' } };
  // jsdom's Blob has no text(); a browser's has.
  const refusedWith = (body: string) => Object.assign(new Error('Request failed with status code 403'),
    { response: { status: 403, data: Object.assign(new Blob([body], { type: 'application/json' }), { text: async () => body }) } });
  let tab: { close: ReturnType<typeof vi.fn>; location: { href: string } };
  beforeEach(() => {
    tab = { close: vi.fn(), location: { href: '' } };
    vi.spyOn(window, 'open').mockReturnValue(tab as any);
    fetched.mockReset();
  });
  afterEach(() => vi.restoreAllMocks());

  it('is asked of the report door with the model, and a refusal is said in the server\'s words', async () => {
    fetched.mockRejectedValue(refusedWith(JSON.stringify({ success: false, error: { code: 'role_required' },
      message: 'The Balance Check is run by accounting or an admin. Your role is sales.' })));
    await run(drawn, { model: 'gl_journal' });
    expect(fetched).toHaveBeenCalledWith('/wcapi/report/run/?report=Balance%20Check&model=gl_journal', { responseType: 'blob' });
    expect(toast).toHaveBeenCalledWith('Balance Check did not open: The Balance Check is run by accounting or an admin. Your role is sales.');
    expect(tab.close).toHaveBeenCalled();
  });
  it('an answer that is no JSON falls back to what the request said', async () => {
    fetched.mockRejectedValue(refusedWith('<html>Bad Gateway</html>'));
    await run(drawn, { model: 'gl_journal' });
    expect(toast).toHaveBeenCalledWith('Balance Check did not open: Request failed with status code 403');
  });
});

describe('export reports on a list', () => {
  const show = async (rows: any[], onExecuteReport = vi.fn(() => true)) => {
    reports.rows = rows;
    render(<ReportsDialog open model="item" context="list" selectedId={null} listRecords={list} readList={readList}
      companyInfo={us} theme={{} as any} fontSize={13} onClose={() => {}} onExecuteReport={onExecuteReport} />);
    await screen.findByText('Price List');
    return onExecuteReport;
  };
  const priceList = { id: 1, name: 'Price List', output_type: 'print', config: {} };
  const adjustmentList = { id: 2, name: 'Inventory Adjustment List', output_type: 'export', category: 'export',
    config: { action: 'inventory_adjustment_list', download: true } };
  const catalog = { id: 3, name: 'Item Catalog Export', output_type: 'export', category: 'export', config: {} };

  it('offers the Inventory Adjustment List, which acts on the selected items, and hands it to the list to run', async () => {
    const ran = await show([priceList, adjustmentList, catalog]);
    await act(async () => { fireEvent.doubleClick(screen.getByText('Inventory Adjustment List')); });
    expect(ran).toHaveBeenCalledWith(adjustmentList);
  });
  it('still hides an export that has no command to run it', async () => {
    await show([priceList, adjustmentList, catalog]);
    expect(screen.queryByText('Item Catalog Export')).toBeNull();
  });
});
