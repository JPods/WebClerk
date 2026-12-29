import { describe, expect, it, vi } from 'vitest';
vi.mock('@/api/wcapi', () => ({ getRecord: vi.fn(), getRecords: vi.fn() }));
import { renderPrintHtml } from './TransactionPrint';
import { formatValue } from '@/components/print/UniversalPrint';
import { SHIPPED_FORMATTING, resolveFormatting } from '@/utils/formatting';

const quote = { ida: '1108-qt', status: 'planned', company: { id: 1, ida: 'C-1', name: 'Acme Co' }, totals: { amount: 1234.5, tax: 61.73, total: 1296.23 },
  lines: [{ item: { ida_item: 'AF-2011', description: 'Boost' }, quantity: { active: 2, remaining: 2 }, price: { unit: 617.25 }, totals: { amount: 1234.5 } }] };

describe("a customer's currency reaches its quote's print", () => {
  it('the detail print shows CA$ for a CAD customer and $ for the rest', () => {
    const cad = resolveFormatting(SHIPPED_FORMATTING, { defaults: { formatting: { currency: 'CAD' } } });
    const html = renderPrintHtml(quote, { name: 'Us' }, {}, 'quote', null, '', cad);
    expect(html).toContain('total: CA$1,296.23');
    expect(html).toContain('tax: CA$61.73');
    const usd = renderPrintHtml(quote, { name: 'Us' }, {}, 'quote', null, '');
    expect(usd).toContain('total: $1,296.23');
  });

  it('the universal print formats every money cell in the formatting it is given', () => {
    const cad = resolveFormatting(SHIPPED_FORMATTING, { defaults: { formatting: { currency: 'CAD', number_precision: 3 } } });
    expect(formatValue(1296.23, 'currency', cad)).toBe('CA$1,296.230');
    expect(formatValue(1296.23, 'number', SHIPPED_FORMATTING)).toBe('1,296.23');
  });
});

describe("the detail print reads the company envelope's name", () => {
  it('in the title and in a header field', () => {
    const layout: any = { sections: [{ type: 'header', columns: [{ title: 'Customer', fields: [{ field: 'company', label: 'Company' }] }] }] };
    const html = renderPrintHtml(quote, { name: 'Us' }, {}, 'quote', layout, '');
    expect(html).toContain('<title>QUOTE_1108-qt_Acme_Co</title>');
    expect(html).toContain('<span class="lbl">Company</span><span>Acme Co</span>');
  });
});

describe('the print page shows record text as text (security audit H6, 2026-11-29)', () => {
  const evil = '<img src=x onerror="alert(1)">';
  const hostile = {
    ida: `Q-1${evil}`, status: evil, company: { name: evil }, terms: evil, conditions_description: evil,
    comments: { public: evil }, customer_name: evil,
    totals: { amount: 1, total: 1 },
    lines: [{ item: { ida_item: evil, description: evil }, quantity: { active: evil, remaining: evil },
              price: { unit: 1 }, totals: { amount: 1 } }],
  };
  const layout: any = { sections: [{ type: 'header', columns: [{ title: evil, fields: [{ field: 'customer_name', label: evil }] }] }] };
  const co = { name: evil, address: { street1: evil, city: evil }, phone: evil };

  it('a description holding <img onerror> comes out as text, never as an element', () => {
    const html = renderPrintHtml(hostile, co, { invoice_comment: evil }, 'quote', layout, evil);
    expect(html).not.toMatch(/<img src=x/i);
    expect(html).not.toContain('onerror="');
    expect(html).toContain('&lt;img src=x onerror=&quot;alert(1)&quot;&gt;');
    // The page's own markup is still markup.
    expect(html).toContain('<table>');
    expect(html).toContain('<img src="/images/logo/webclerk.png"');
  });
});

describe('an amount the server did not send is not printed as 0', () => {
  const line = (totals: any, unit: any = 10) => ({ item: { ida_item: 'A' }, quantity: { active: 1 }, price: { unit }, totals });
  const print = (record: any) => renderPrintHtml(record, { name: 'Us' }, {}, 'invoice', null, '');
  const foot = (html: string) => /<tfoot>(.*?)<\/tfoot>/s.exec(html)?.[1].replace(/<[^>]+>/g, ' ').trim().split(/\s+/);

  it('the total says it is not available; tax and shipping are left out', () => {
    const html = print({ ...quote, totals: {}, lines: [line({ amount: 10 }), line({})] });
    expect(html).toContain('total: Not available');
    expect(html).not.toMatch(/tax:|ship:|\$0\.00|>0\.00/);
    expect(foot(html)).toEqual(['2']);                      // the count of goods, and no sum of a part of the lines
  });

  it('the lines are summed when each has its amount, and never passed off as the total', () => {
    const html = print({ ...quote, totals: {}, lines: [line({ amount: 10 }), line({ amount: 5.5 })] });
    expect(foot(html)).toEqual(['2', '15.50']);
    expect(html).toContain('total: Not available');
  });

  it('a true 0 is printed', () => {
    const html = print({ ...quote, totals: { amount: 0, tax: 0, shipping: 0, total: 0 }, lines: [line({ amount: 0 }, 0)] });
    expect(html).toContain('tax: $0.00');
    expect(html).toContain('ship: $0.00');
    expect(html).toContain('total: $0.00');
    expect(foot(html)).toEqual(['1', '0.00']);
  });
});

it('prints figures that add up to the total: other, and the price after a discount (L2a-063)', () => {
  const doc = { ...quote, totals: { amount: 90, tax: 5, shipping: 3, other: 2, total: 100 },
    lines: [{ item: { ida_item: 'A' }, quantity: { active: 2 }, price: { unit: 50, discount_percent: 10 }, totals: { amount: 90, discounted_unit: 45 } }] };
  const html = renderPrintHtml(doc, { name: 'Us' }, {}, 'quote', null, '');
  for (const said of ['tax: $5.00', 'ship: $3.00', 'other: $2.00', 'total: $100.00', 'disc price', '45.00']) expect(html).toContain(said);
  expect(html).not.toContain('finance charge');
  expect(renderPrintHtml(quote, { name: 'Us' }, {}, 'quote', null, '')).not.toContain('disc price');
});

describe('the public comments print as lines', () => {
  it('when, who and what, escaped, and nothing when there are none', () => {
    const entry = (mgs: string) => ({ time: 'Dec 29, 2026, 09:12 AM CST', user: 'Ann', mgs });
    const html = renderPrintHtml({ ...quote, comments: { public: [entry('Emailed: Your Quote, to Real Buyer'), entry('<b>')] } }, {}, {}, 'quote', null, '');
    expect(html).toContain('Dec 29, 2026, 09:12 AM CST — Ann: Emailed: Your Quote, to Real Buyer<br>');
    expect(html).toContain('Ann: &lt;b&gt;');
    expect(html).not.toContain('[object Object]');
    expect(renderPrintHtml({ ...quote, comments: { public: [] } }, {}, {}, 'quote', null, '')).not.toContain('Notes:');
  });
});
