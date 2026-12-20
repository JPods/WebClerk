import { beforeEach, describe, expect, it, vi } from 'vitest';

const post = vi.fn();
vi.mock('@/api/axios', () => ({ default: { post: (...a: any[]) => post(...a) } }));
vi.mock('@/api/wcapi', () => ({ getRecords: async () => ({ results: [] }), manageAction: vi.fn(), recordPath: (m: string, id: number) => `/wcapi/${m}/${id}/` }));
import { generatePrintHtml, withPacked } from './UniversalPrint';
import packedReply from './__fixtures__/orderPacked.json';

const form = (field: string, model = 'order') => ({ model, title: 'Packing Slip', sections: [
  { type: 'line_items', columns: [{ field: 'item.description' }, { field, label: 'Qty Shipped', format: 'number' }] }] }) as any;
const order = { id: 5, lines: [{ id: 1, item: { description: 'Bolt' }, quantity: { active: 10 } },
  { id: 2, item: { description: 'Nut' }, quantity: { active: 8 } }] };

describe("an order's packing slip prints what was packed in the shipment (Bill, 2026-12-18, Q314)", () => {
  beforeEach(() => { post.mockReset().mockResolvedValue({ data: packedReply }); });

  it('takes the figure from the server, 0 for a line not packed', async () => {
    const data = await withPacked(order, form('quantity.packed'));
    expect(post).toHaveBeenCalledWith('/wcapi/order/5/packed/', {});
    expect(data.lines.map((l: any) => l.quantity)).toEqual([{ active: 10, packed: 6 }, { active: 8, packed: 0 }]);
    expect(generatePrintHtml(data, {}, form('quantity.packed'))).toMatch(/Bolt<\/td><td[^>]*>6.00<.*Nut<\/td><td[^>]*>0.00</s);
    expect(order.lines[0].quantity).toEqual({ active: 10 });
  });

  it('asks for nothing when the form does not print it', async () => {
    expect(await withPacked(order, form('quantity.remaining'))).toBe(order);
    expect(await withPacked(order, form('quantity.packed', 'invoice'))).toBe(order);
    expect(post).not.toHaveBeenCalled();
  });
});
