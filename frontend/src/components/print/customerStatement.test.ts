import { readFileSync } from 'node:fs';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const get = vi.fn();
const manageAction = vi.fn().mockResolvedValue({});
vi.mock('@/api/axios', () => ({ default: { get: (...a: any[]) => get(...a) } }));
vi.mock('@/api/wcapi', () => ({ getRecords: async () => ({ results: [] }), manageAction: (...a: any[]) => manageAction(...a), recordPath: vi.fn() }));
import { generatePrintHtml, openUniversalPrint, withStatement } from './UniversalPrint';
import { SHIPPED_FORMATTING } from '@/utils/formatting';
import reply from './__fixtures__/customerStatement.json';

// The Statement as it ships, its notices with it.
const { config } = JSON.parse(readFileSync('../backend/init-bundle.json', 'utf8')).reports
  .find((r: any) => r.name === 'Statement');
const customer = { id: 9, ida: '9', company: 'Acme Inc' };
const aged = (days_past_due: number) => ({ ...customer, rows: [], statement: { ...reply.data.statement, days_past_due } });
const notice = (days: number, rules: any[]) => {
  const html = generatePrintHtml(aged(days), {}, config.form, { statement: { comments: rules } });
  return /class="up-conditional-text"[^>]*>([^<]*)</.exec(html)?.[1];
};

describe('the Customer Statement prints what the customer owes (2026-12-20)', () => {
  beforeEach(() => { get.mockReset().mockResolvedValue({ data: reply }); manageAction.mockClear(); });

  it('lists the open invoices and payments the server ages, with their totals', async () => {
    const data = await withStatement(customer, config.form);
    expect(get).toHaveBeenCalledWith('/wcapi/reports/statement/9/');
    const html = generatePrintHtml(data, {}, config.form, config);
    expect(html).not.toContain('No records.');
    for (const text of ['1001-inv', '1002-inv', '1003-cash', '$75.00', '-$5.00']) expect(html).toContain(text);
    expect(html).toMatch(/Total Due<\/span><span>\$110\.00</);
    expect(html).toMatch(/61\+ Days<\/span><span>\$40\.00</);
    expect(html).toMatch(/Unapplied Payments \(- is in your favor\)<\/span><span>-\$5\.00</);
    expect(html).toContain('<title>STATEMENT_9_Acme_Inc</title>');     // one customer's, not a list
  });

  it('says which way each payment went, and lists those that cancel to nothing', async () => {
    const pay = reply.data.statement.lines[2];
    const out = { ...pay, type: 'Paid to customer', number: '1004-cash', original: 5, balance: 5, credits: 5 };
    const statement = { ...reply.data.statement, credits: 0, balance_due: 0, lines: [pay, out] };
    const doc = new DOMParser().parseFromString(
      generatePrintHtml({ ...customer, rows: statement.lines, statement }, {}, config.form, config), 'text/html');
    const rows = [...doc.querySelectorAll('tbody tr')].map((tr) => [...tr.querySelectorAll('td')].map((td) => td.textContent));
    expect(rows.map((r) => [r[0], r[1], r[5]])).toEqual(
      [['Payment received', '1003-cash', '-$5.00'], ['Paid to customer', '1004-cash', '$5.00']]);
    expect(doc.body.textContent).toContain('Unapplied Payments (- is in your favor)$0.00');
  });

  it('prints the due date that is stored, in any time zone', async () => {
    const html = generatePrintHtml(await withStatement(customer, config.form), {}, config.form, config, SHIPPED_FORMATTING);
    expect(html).toMatch(/Oct 0?5, 2026|10\/0?5\/2026|2026-10-05/);
  });

  it('asks for nothing when the form is another customer document or a list', async () => {
    const card = { model: 'customer', sections: [{ type: 'footer', fields: [] }] } as any;
    expect(await withStatement(customer, card)).toBe(customer);
    const list = { rows: [customer] };
    expect(await withStatement(list, { model: 'customer', sections: [{ type: 'data_table', columns: [] }] } as any)).toBe(list);
    expect(get).not.toHaveBeenCalled();
  });

  it('is logged as printed for the customer, not for its invoices', async () => {
    const w = { document: { open: vi.fn(), write: vi.fn(), close: vi.fn(), querySelector: vi.fn(), querySelectorAll: () => [] }, print: vi.fn() };
    vi.stubGlobal('window', Object.assign(window, { open: () => w }));
    await openUniversalPrint(customer, {}, config.form, { formatting: SHIPPED_FORMATTING, reportConfig: config, autoprint: false });
    expect(w.document.write.mock.calls[0][0]).toContain('1001-inv');
    expect(manageAction).toHaveBeenCalledWith('log_report_print', expect.objectContaining({ ids: [9], count: 1 }));
  });
});

describe('past-due notices (Bill, 2026-12-20, Q412)', () => {
  const rules: any[] = config.statement.comments;
  const thanks = rules.find((r) => r.default).text;
  const FINAL = 'FINAL NOTICE: Your account is over 90 days past due. No further orders will be shipped until we '
    + 'receive payment in full. Immediate payment is required to avoid collection action.';
  const OVER_60 = 'Your account is over 60 days past due. Please contact us immediately to arrange payment.';
  const OVER_30 = 'Your account is over 30 days past due. Please remit payment now.';
  const LATE = 'Your account is past due. Please remit payment at your earliest convenience.';

  it.each([[1, LATE], [30, LATE], [31, OVER_30], [60, OVER_30], [61, OVER_60], [90, OVER_60], [91, FINAL], [400, FINAL]])(
    'an account %i days late gets the notice for its age', (days, text) => {
      expect(notice(days, rules)).toBe(text);
    });

  it('none is sent when nothing is past due', () => {
    expect(notice(0, rules)).toBe(thanks);
  });

  it('only the over-90 notice says orders will not ship', () => {
    expect(rules.filter((r) => /shipped/.test(r.text)).map((r) => r.when)).toEqual(['statement.days_past_due > 90']);
  });
});
