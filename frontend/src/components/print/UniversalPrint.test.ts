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
  // Each party block as the server fills it: the street must reach the paper.
  const party = (role: string) => ({ company: `${role} co`, attention: `${role} person`, full_address: `${role} street` });
  const parties: Record<string, string[]> = { quote: ['bill_to', 'ship_to'], order: ['bill_to', 'ship_to'],
    invoice: ['bill_to', 'ship_to'], workorder: ['bill_to', 'ship_to'], purchase: ['vendor', 'bill_to', 'ship_to'] };
  const filled = (model: string) => ({ ...doc({ lines: [line] }),
    addresses: Object.fromEntries((parties[model] || []).map((r) => [r, party(r)])),
    ...(model === 'cash' ? { company: { name: 'Beacon', full_address: 'payer street' } } : {}) });
  const withAddress = found.flatMap((f) => (f.form.sections as any[]).filter((s) => s.type === 'address_blocks')
    .flatMap((s) => s.columns).filter((c: any) => (c.fields || []).some((x: any) => x.label === 'Address'))
    .map((c: any) => [f.model, f.name, c.title, f.form, c] as const))
    .filter(([model]) => parties[model] || model === 'cash');
  it.each(withAddress)('%s: %s: %s has its address', (model, _name, _title, form, column) => {
    const html = generatePrintHtml(filled(model), us, { ...form, sections: [{ type: 'address_blocks', columns: [column] }] });
    expect(html).toMatch(/Address<\/span><span>\w+ street/);
  });
  it.each([...Object.keys(parties), 'cash'])('the default form of %s prints its addresses', async (model) => {
    const html = generatePrintHtml(filled(model), us, await fetchPrintLayout(model));
    for (const street of model === 'cash' ? ['payer street'] : [model === 'purchase' ? 'vendor street' : 'bill_to street', 'ship_to street']) {
      expect(html).toContain(street);
    }
  });
  it('cash prints its amount, method and reference, by the receipt and by default', async () => {
    const cash = { ...filled('cash'), amount: 96.7, method: 'check', reference_number: '6060', customer: 5613 };
    const receipt = found.find((f) => f.name === 'Cash Receipt')!.form;
    for (const form of [receipt, await fetchPrintLayout('cash')]) {
      const html = generatePrintHtml(cash, us, form);
      for (const said of ['96.70', 'check', '6060', 'payer street', '5613']) expect(html).toContain(said);
    }
  });
  it('a select prints its label, and a value its list does not have as stored', async () => {
    const lists = { status: { type: 'select', options: [{ value: 'open', label: 'Open for work' }] },
      method: { type: 'select', options: [{ value: 'check', label: 'Paper check' }] } };
    const form: any = { model: 'cash', sections: [{ type: 'company_header' }, { type: 'detail_fields', fields: [{ field: 'method', label: 'method' }] }] };
    expect(generatePrintHtml(doc({ method: 'check' }), us, form, undefined, undefined, lists)).toMatch(/Open for work[^]*Paper check/);
    expect(generatePrintHtml(doc({ method: 'barter' }), us, form, undefined, undefined, lists)).toContain('barter');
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

describe('a printed column of lines is summed only when every line has the amount', () => {
  const layout: any = { model: 'invoice', title: 'Invoice', sections: [{ type: 'line_items', show_footer_totals: true, columns: [
    { field: 'quantity.active', label: 'Qty' }, { field: 'totals.amount', label: 'Amount', format: 'currency' }] }] };
  const foot = (lines: any[]) => [...(/<tfoot>(.*?)<\/tfoot>/s.exec(generatePrintHtml(doc({ lines }), us, layout))?.[1] ?? '')
    .matchAll(/<td[^>]*>(.*?)<\/td>/g)].map((m) => m[1]);
  it.each([
    [[{ quantity: { active: 2 }, totals: { amount: 10 } }, { quantity: { active: 1 }, totals: { amount: 5 } }], ['3', '$15.00']],
    [[{ quantity: { active: 2 }, totals: { amount: 10 } }, { quantity: { active: 1 }, totals: {} }], ['3', '']],
    [[{ quantity: { active: 2 }, totals: { amount: 0 } }], ['2', '$0.00']],
  ])('%j', (lines, expected) => { expect(foot(lines)).toEqual(expected); });
});
