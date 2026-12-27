import { describe, expect, it } from 'vitest';
import { goodsWeight, itemsOf, leftAfter, leftNow, lineFor, putIn, quantityInFront, takeOut, type Box, type PackLine } from './packing';

const line = (line_id: number, over: Partial<PackLine> = {}): PackLine => ({
  line_id, line_number: line_id, item_id: 7, item_ida: 'BOLT', item_name: '', ordered: 10, packed: 0,
  left: 10, weight_each: 2, carton: 1, ...over,
});

describe('the open box', () => {
  it('reads a quantity in front of a code', () => {
    expect(quantityInFront('12 ABC')).toEqual({ quantity: 12, code: 'ABC' });
    expect(quantityInFront('ABC')).toBeNull();
    expect(quantityInFront('012345678905')).toBeNull();
    expect(quantityInFront('0 ABC')).toBeNull();
  });
  it('takes no more than the line has left', () => {
    const first = putIn({}, line(1), 8);
    expect(first.box).toEqual({ 1: 8 });
    const over = putIn(first.box, line(1), 3);
    expect(over.box).toBe(first.box);
    expect(over.refused).toContain('only 2 left');
    expect(putIn({ 1: 10 }, line(1), 1).refused).toContain('Put it back');
    expect(putIn({}, line(1), 0).refused).toBeTruthy();
  });
  it('moves a scan to the item\'s next line once the first is full in this box', () => {
    const lines = [line(1, { left: 2 }), line(2, { item_id: 9 }), line(3, { left: 5 })];
    expect(lineFor(lines, 1, {})?.line_id).toBe(1);
    expect(lineFor(lines, 1, { 1: 2 })?.line_id).toBe(3);
    expect(lineFor(lines, 1, { 1: 2, 3: 5 })?.line_id).toBe(1);
  });
  it('weighs the goods only when every line has a weight', () => {
    expect(goodsWeight({ 1: 3 }, [line(1)])).toBe(6);
    expect(goodsWeight({ 1: 3, 2: 1 }, [line(1), line(2, { weight_each: null })])).toBeNull();
  });
  it('takes what closed boxes hold off what is left', () => {
    const closed = { items: [{ line_id: 1, description: 'BOLT', quantity: 4 }] } as Box;
    expect(leftAfter([line(1), line(2)], [closed, closed]).map((l) => l.left)).toEqual([2, 10]);
  });
  it('takes a line out and lists the rest', () => {
    expect(itemsOf(takeOut({ 1: 3, 2: 4 }, 1))).toEqual([{ line_id: 2, quantity: 4 }]);
    expect(leftNow(line(1), { 1: 4 })).toBe(6);
  });
});
