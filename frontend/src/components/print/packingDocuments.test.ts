import { beforeEach, expect, it, vi } from 'vitest';

const getRecords = vi.fn();
const post = vi.fn();
vi.mock('@/api/axios', () => ({ default: { post: (...a: unknown[]) => post(...a) } }));
vi.mock('@/api/wcapi', () => ({ getRecords: (...a: unknown[]) => getRecords(...a), manageAction: vi.fn(),
  recordPath: (model: string, id: number) => `/wcapi/${model}/${id}/` }));
import { generatePrintHtml, withPackages } from './UniversalPrint';
import init from '../../../../backend/init-bundle.json';

const layout = (ida: string) => (init as any).reports.find((r: any) => r.ida === ida).config.form;
const pack = (id: number, more: object) => ({ id, ida: `7-so-b${id}`, kind: 'box', carrier: 'UPS', service: '', tracking: '', measure: { weight: 0 },
  contents: { items: [] }, ship_to: { company: '', attention: '', full_address: '1 Dock St' }, costs: { freight: 4242 }, ...more });
const first = pack(1, { tracking: '1Z9', measure: { weight: 12 }, contents: { items: [{ line_id: 1, ida: 'BOLT', description: 'Hex', quantity: 6 }] } });
const second = pack(2, { contents: { items: [{ line_id: 2, ida: '<NUT>', description: '', quantity: 4 }] } });
const invoice = { id: 9, ida: '9-inv', addresses: { ship_to: { full_address: 'Elsewhere now' } }, totals: { total: 777 } };

beforeEach(() => { getRecords.mockReset().mockResolvedValue({ results: [second, first] }); post.mockReset(); });

it('prints an invoice\'s packages, then a slip for each with its goods, where it went and a place for its label', async () => {
  const form = layout('RPT-INVOICE-PACKING');
  const html = generatePrintHtml(await withPackages(invoice, form), { name: 'Us' }, form);
  expect(getRecords).toHaveBeenCalledWith('package', expect.objectContaining({ invoice_id: 9 }));
  const pages = html.split('class="up-box-slip');
  expect(pages).toHaveLength(3);
  expect(pages[0]).toMatch(/box 7-so-b1.*1Z9.*box 7-so-b2/s);
  expect(pages[1]).toMatch(/1 of 2.*1 Dock St.*1Z9.*12 lb.*BOLT.*Hex.*6.*shipping label/s);
  expect(pages[1]).not.toContain('Elsewhere');
  expect(pages[2]).toContain('&lt;NUT&gt;');
  expect(html).not.toMatch(/777|4242/);
});

it('says so when the invoice has no packages', async () => {
  getRecords.mockResolvedValue({ results: [] });
  const form = layout('RPT-INVOICE-PACKING');
  expect(generatePrintHtml(await withPackages(invoice, form), {}, form)).toContain('No packages on this invoice');
});

it('prints one package\'s slip from the package itself', async () => {
  const form = layout('RPT-PACKAGE-SLIP');
  const pages = generatePrintHtml(await withPackages(first, form), { name: 'Us' }, form).split('class="up-box-slip');
  expect(pages).toHaveLength(2);
  expect(pages[1]).toMatch(/box 7-so-b1.*1 Dock St.*BOLT.*shipping label/s);
  expect(getRecords).not.toHaveBeenCalled();
});

it('prints the package\'s ida as the server\'s bars, with where it is going', async () => {
  post.mockResolvedValue({ data: { data: { result: { bars: '1101' } } } });
  const form = layout('RPT-PACKAGE-TAG');
  const html = generatePrintHtml(await withPackages(first, form), {}, form);
  expect(post).toHaveBeenCalledWith('/wcapi/package/1/barcode/', {});
  expect(html).toContain('<rect x="10" y="0" width="2" height="40"/><rect x="13" y="0" width="1" height="40"/>');
  expect(html).toMatch(/7-so-b1.*1 Dock St.*1Z9/s);
  expect(html).not.toContain('4242');
});
