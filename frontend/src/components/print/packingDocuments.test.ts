import { expect, it, vi } from 'vitest';

vi.mock('@/api/axios', () => ({ default: {} }));
vi.mock('@/api/wcapi', () => ({ getRecords: async () => ({ results: [] }), manageAction: vi.fn(), recordPath: () => '' }));
import { generatePrintHtml } from './UniversalPrint';
import init from '../../../../backend/init-bundle.json';

const layout = (init as any).reports.find((r: any) => r.ida === 'RPT-INVOICE-PACKING').config.form;
const box = (id: string, more: object) => ({ id, parent_id: '', type: 'box', tracking: '', weight: 0, items: [], ...more });
const invoice = { id: 9, ida: '9-inv', addresses: { ship_to: { full_address: '1 Dock St' } }, shipping: { carrier: 'UPS', packages: [
  box('1', { tracking: '1Z9', weight: 12, parent_id: '3', items: [{ line_id: 1, description: 'BOLT', quantity: 6 }] }),
  box('2', { items: [{ line_id: 2, description: '<NUT>', quantity: 4 }] }),
  box('3', { type: 'pallet', weight: 12 })] }, totals: { total: 777 } };

it('prints the shipment, then a slip for each box with its goods and a place for its label', () => {
  const pages = generatePrintHtml(invoice, { name: 'Us' }, layout).split('class="up-box-slip');
  expect(pages).toHaveLength(4);
  expect(pages[0]).toMatch(/box 1.*1Z9.*box 2.*pallet 3/s);
  expect(pages[1]).toMatch(/1 of 3.*on pallet 3.*1 Dock St.*1Z9.*12 lb.*BOLT.*6.*shipping label/s);
  expect(pages[2]).toContain('&lt;NUT&gt;');
  expect(pages[3]).toMatch(/holds.*box 1/s);
  expect(pages.join('')).not.toContain('777');
});

it('says so when the invoice has no boxes', () => {
  expect(generatePrintHtml({ id: 9, ida: '9-inv' }, {}, layout)).toContain('No boxes on this invoice');
});
