import { readFileSync } from 'node:fs';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const get = vi.fn();
const manageAction = vi.fn().mockResolvedValue({});
vi.mock('@/api/axios', () => ({ default: { get: (...a: any[]) => get(...a) } }));
vi.mock('@/api/wcapi', () => ({ manageAction: (...a: any[]) => manageAction(...a), recordPath: vi.fn() }));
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
    expect(html).toMatch(/Unapplied Payments<\/span><span>-\$5\.00</);
    expect(html).toContain('<title>STATEMENT_9_Acme_Inc</title>');     // one customer's, not a list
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
    const w = { document: { open: vi.fn(), write: vi.fn(), close: vi.fn() }, print: vi.fn() };
    vi.stubGlobal('window', Object.assign(window, { open: () => w }));
    await openUniversalPrint(customer, {}, config.form, { formatting: SHIPPED_FORMATTING, reportConfig: config, autoprint: false });
    expect(w.document.write.mock.calls[0][0]).toContain('1001-inv');
    expect(manageAction).toHaveBeenCalledWith('log_report_print', expect.objectContaining({ ids: [9], count: 1 }));
  });
});

describe('past-due notices', () => {
  const rules: any[] = config.statement.comments;
  const thanks = rules.find((r) => r.default).text;

  it('a late account gets neither a held notice nor thanks for paying on time (Q412)', () => {
    for (const days of [1, 31, 61, 91]) expect(notice(days, rules)).toBeUndefined();
    expect(notice(0, rules)).toBe(thanks);
  });

  it('released, each age group has its own, and none is sent when nothing is past due', () => {
    const released = rules.map(({ held: _held, ...r }) => r);
    const said = (days: number) => released.findIndex((r) => r.text.replace(/&/g, '&amp;') === notice(days, released));
    expect([91, 400].map(said)).toEqual([0, 0]);
    expect([61, 90].map(said)).toEqual([1, 1]);
    expect([31, 60].map(said)).toEqual([2, 2]);
    expect([1, 30].map(said)).toEqual([3, 3]);
    expect(notice(0, released)).toBe(thanks);
    expect(new Set(released.map((r) => r.text)).size).toBe(5);
  });
});
