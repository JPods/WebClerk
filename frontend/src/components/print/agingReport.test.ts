import { readFileSync } from 'node:fs';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const get = vi.fn();
const manageAction = vi.fn().mockResolvedValue({});
vi.mock('@/api/axios', () => ({ default: { get: (...a: any[]) => get(...a) } }));
vi.mock('@/api/wcapi', () => ({ getRecords: async () => ({ results: [] }), manageAction: (...a: any[]) => manageAction(...a), recordPath: vi.fn() }));
import { generatePrintHtml, isAgingReport, openUniversalPrint, withAging } from './UniversalPrint';
import { SHIPPED_FORMATTING } from '@/utils/formatting';
import reply from './__fixtures__/agedReceivables.json';

// The Aging Report as it ships.
const { config } = JSON.parse(readFileSync('../backend/init-bundle.json', 'utf8')).reports
  .find((r: any) => r.name === 'Aging Report');
const page = async (data: any) => new DOMParser().parseFromString(
  generatePrintHtml(await withAging(data, config.form), {}, config.form, config), 'text/html');
const cells = (tr: Element | null | undefined) => [...(tr?.querySelectorAll('td') ?? [])].map((td) => td.textContent);
const rowOf = (doc: Document, company: string) =>
  [...doc.querySelectorAll('tbody tr')].find((tr) => cells(tr)[1] === company);

describe('the Aging Report shows unapplied payments (Bill, 2026-12-20)', () => {
  beforeEach(() => { get.mockReset().mockResolvedValue({ data: reply }); manageAction.mockClear(); });

  it('prints aged, unapplied and net for each customer, and their totals', async () => {
    const doc = await page({ whole: true });
    expect(cells(rowOf(doc, 'Acme Inc'))).toEqual(
      ['9', 'Acme Inc', '$135.00', '$0.00', '$0.00', '$40.00', '$175.00', '-$5.00', '$170.00']);
    expect(cells(doc.querySelector('tfoot tr')).slice(6)).toEqual(['$205.00', '-$42.00', '$163.00']);
    expect(reply.data.grand_totals.balance_due).toBe(163);
  });

  it('lists a customer who only has a payment, and the payments of no customer', async () => {
    const doc = await page({ whole: true });
    expect(cells(rowOf(doc, 'Paid Ahead')).slice(6)).toEqual(['$0.00', '-$20.00', '-$20.00']);
    expect(cells(rowOf(doc, '(no customer)')).slice(6)).toEqual(['$0.00', '-$17.00', '-$17.00']);
  });

  it('names each payment under its customer: number, date, amount and what is left', async () => {
    const doc = await page({ whole: true });
    const under = rowOf(doc, '(no customer)')!.nextElementSibling!;
    expect(under.className).toBe('up-detail-row');
    expect(under.textContent).toMatch(/1007-cash.*2026.*Amount -\$80\.00.*Remaining -\$17\.00/);
    expect(doc.querySelectorAll('.up-detail-row')).toHaveLength(3);
  });

  it('only a customer with a payment to apply stands out', async () => {
    const doc = await page({ whole: true });
    expect(rowOf(doc, 'Paid Ahead')!.querySelector('.up-flag')?.textContent).toBe('-$20.00');
    expect(rowOf(doc, 'Square Deal')!.querySelector('.up-flag')).toBeNull();
    expect(doc.querySelector('tfoot .up-flag')?.textContent).toBe('-$42.00');
  });

  it('an invoice that names no customer is named on that line', async () => {
    const lost = { ...reply.data.customers[2].lines[0], number: '1009-inv' };
    const customers = reply.data.customers.map((c) => (c.id === null ? { ...c, lines: [...c.lines, lost] } : c));
    get.mockResolvedValue({ data: { data: { ...reply.data, customers } } });
    const doc = await page({ whole: true });
    const under = rowOf(doc, '(no customer)')!.nextElementSibling!.nextElementSibling!;
    expect(under.textContent).toMatch(/Invoice1009-inv.*Remaining \$30\.00/);
    expect(doc.body.textContent).not.toContain('1006-inv');
  });

  it('a payment received and one paid out that cancel are flagged and listed', async () => {
    const [acme] = reply.data.customers;
    const pay = acme.lines.find((l) => l.credits)!;
    const even = { ...acme, id: 20, company: 'Evens', aging: { ...acme.aging, credits: 0 },
      lines: [pay, { ...pay, type: 'Paid to customer', number: '1008-cash', original: 5, balance: 5, credits: 5 }] };
    get.mockResolvedValue({ data: { data: { ...reply.data, customers: [even] } } });
    const doc = await page({ whole: true });
    expect(rowOf(doc, 'Evens')!.querySelector('.up-flag')?.textContent).toBe('$0.00');
    expect([...doc.querySelectorAll('.up-detail-row')].map((r) => r.textContent)).toEqual([
      expect.stringContaining('Remaining -$5.00'), expect.stringMatching(/Paid to customer.*Remaining \$5\.00/)]);
  });

  it('for picked customers prints those and no others', async () => {
    const doc = await page({ rows: [{ id: 14 }, { id: 77 }] });
    expect(doc.querySelectorAll('tbody tr:not(.up-group-header):not(.up-subtotal-row)')).toHaveLength(1);
    expect(cells(doc.querySelector('tfoot tr'))[8]).toBe('$30.00');
  });

  it('with customers omitted prints all the others and the payments of no customer, and its heading says so', async () => {
    const doc = await page({ whole: true, omit: [9], scope: '1 omitted' });
    expect(rowOf(doc, 'Acme Inc')).toBeUndefined();
    expect(cells(rowOf(doc, '(no customer)'))[8]).toBe('-$17.00');
    expect(cells(doc.querySelector('tfoot tr'))[8]).toBe('-$7.00');
    expect(doc.querySelector('.up-doc-id')?.textContent).toBe('3 records · 1 omitted');
  });

  it('is logged for the customers it printed', async () => {
    const w = { document: { open: vi.fn(), write: vi.fn(), close: vi.fn(), querySelector: vi.fn(), querySelectorAll: () => [] }, print: vi.fn() };
    vi.stubGlobal('window', Object.assign(window, { open: () => w }));
    await openUniversalPrint(async () => ({ whole: true }), {}, config.form, { formatting: SHIPPED_FORMATTING, autoprint: false });
    expect(manageAction).toHaveBeenCalledWith('log_report_print', expect.objectContaining({ ids: [9, 12, 14], count: 4 }));
  });

  it('another list of customers asks the server for nothing', async () => {
    const list = { model: 'customer', sections: [{ type: 'data_table', columns: [{ field: 'company' }] }] } as any;
    const data = { rows: [{ id: 1 }] };
    expect(isAgingReport(list)).toBe(false);
    expect(await withAging(data, list)).toBe(data);
    expect(get).not.toHaveBeenCalled();
  });
});
