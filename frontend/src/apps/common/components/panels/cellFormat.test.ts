import { describe, expect, it } from 'vitest';
import { formatCell } from './cellFormat';

describe('formatCell — money keeps its cents', () => {
  it('a column saved as currency shows .00 even when the behavior typed it number', () => {
    // cash.available: behavior type number, column format currency — 115.50 once showed as 116
    expect(formatCell(115.5, 'available', { type: 'number', format: 'currency' })).toBe('115.50');
  });
  it('a plain number column keeps whole units', () => {
    expect(formatCell(115.5, 'count', { type: 'number' })).toBe('116');
  });
  it('a quantity shows the decimals it has, and a whole one stays whole', () => {
    expect(formatCell(7.5, 'quantity.active', { type: 'number' })).toBe('7.5');
    expect(formatCell(40, 'quantity.active', { type: 'number' })).toBe('40');
    // a line's columns have short names, and the company's qty_precision is the fewest shown
    expect(formatCell(32.5, 'remaining', { type: 'number', precision: 0, quantity: true })).toBe('32.5');
    expect(formatCell(7.5, 'qty', { type: 'number', precision: 2, quantity: true })).toBe('7.50');
  });
});
