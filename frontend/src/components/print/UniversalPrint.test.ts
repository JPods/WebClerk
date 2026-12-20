import { readFileSync } from 'node:fs';
import { describe, expect, it, vi } from 'vitest';
vi.mock('@/api/wcapi', () => ({ getRecord: vi.fn(), getRecords: vi.fn(), manageAction: vi.fn() }));
import { companyText, generatePrintHtml } from './UniversalPrint';
import { fetchPrintLayout } from '@/hooks/usePrintLayout';

const us = { name: 'Us' };
const doc = (extra: object = {}) => ({ id: 5, ida: '1042', status: 'open',
  company: { id: 5527, ida: '5527', name: 'Beacon LLC 23', is_individual: false },
  totals: { amount: 10, total: 10 }, lines: [], ...extra });
const title = (html: string) => /<title>(.*?)<\/title>/.exec(html)?.[1];

describe("a document prints its company envelope's name", () => {
  it.each(['invoice', 'cash', 'order', 'quote', 'purchase', 'requisition', 'receipt', 'workorder'])('%s', async (model) => {
    const layout = await fetchPrintLayout(model);
    const html = generatePrintHtml(doc(), us, layout);
    expect(title(html)).toBe(`${layout.title?.toUpperCase()}_1042_Beacon_LLC_23`);
    expect(html).toContain('<span class="up-addr-label">Company</span><span>Beacon LLC 23</span>');
    expect(html).not.toContain('[object Object]');
  });

  it('a list report groups and prints rows by that name', () => {
    const layout: any = { model: 'invoice', title: 'Open', sections: [
      { type: 'data_table', group_by: 'company', columns: [{ field: 'company', label: 'Company' }] }] };
    const html = generatePrintHtml({ rows: [doc(), doc({ id: 6 })] }, us, layout);
    expect(html).toContain('company: Beacon LLC 23 (2)');
    expect(html).toContain('<td>Beacon LLC 23</td>');
  });

  it("a statement prints the customer's own company column, which is text", () => {
    const layout: any = { model: 'customer', title: 'Statement', sections: [
      { type: 'footer', fields: [{ field: 'company', label: 'Account' }] }] };
    const html = generatePrintHtml({ id: 9, ida: '9', company: 'Acme Inc' }, us, layout);
    expect(title(html)).toBe('STATEMENT_9_Acme_Inc');
    expect(html).toContain('<div>Acme Inc</div>');
  });

  it('an envelope with no name shows the gap; no other field stands in', () => {
    expect(companyText({ id: 5, ida: '5527' })).toBe('');
    expect(companyText(undefined)).toBe('');
  });
});

describe('every print form we ship prints with content', () => {
  const found: { name: string; model: string; form: any }[] = [];
  const walk = (n: any): void => {
    if (!n || typeof n !== 'object') return;
    if (n.target_model && n.config?.form?.sections) found.push({ name: n.name, model: n.target_model, form: n.config.form });
    Object.values(n).forEach(walk);
  };
  for (const bundle of ['init', 'demo']) walk(JSON.parse(readFileSync(`../backend/${bundle}-bundle.json`, 'utf8')));
  const line = { id: 1, item: { ida_item: 'AF-1', description: 'Bolt' }, quantity: { active: 5, remaining: 3, packed: 2 },
    physical: { weight: { unit: 'lb', value: 4 } }, price: { unit: 1 }, cost: { unit: 1 }, totals: { amount: 5 } };

  it('finds the forms', () => {
    expect(found.map((f) => f.name)).toEqual(expect.arrayContaining(
      ['Invoice', 'Cash Receipt', 'Pick Ticket', 'Packing Slip']));
  });
  it.each(found.map((f) => [f.model, f.name, f.form] as const))('%s: %s', (_model, _name, form) => {
    const html = generatePrintHtml(doc({ lines: [line], rows: [doc()] }), us, form);
    expect(html).not.toContain('[object Object]');
  });
  it('a weight prints its value and unit; a signature block with only a label is a line to sign', () => {
    const form: any = { model: 'order', sections: [
      { type: 'line_items', columns: [{ field: 'physical.weight', label: 'Weight', format: 'number' }] },
      { type: 'signature', blocks: [{ label: 'Pulled by' }, { label: 'Customer', lines: ['Signature'] }] }] };
    const html = generatePrintHtml(doc({ lines: [line] }), us, form);
    expect(html).toContain('<td>4.00 lb</td>');
    expect(html).toContain('<div class="up-sig-line">Pulled by</div>');
    expect(html).toContain('<div class="up-sig-line">Signature</div>');
  });
});
