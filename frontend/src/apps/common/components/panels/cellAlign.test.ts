import { describe, it, expect } from 'vitest';
import { cellAlign } from './cellFormat';

describe('cellAlign: a number is right-justified (Bill, 2026-11-28)', () => {
  it('rights a numeric column with no alignment', () => {
    expect(cellAlign('price.retail', {}, 12.5)).toBe('right');
  });
  it('rights a numeric column whose layout carries the old default left', () => {
    expect(cellAlign('quantity.on_hand', { align: 'left' }, 40)).toBe('right');
  });
  it('keeps left on text', () => {
    expect(cellAlign('name', { align: 'left' }, 'Widget')).toBe('left');
  });
  it('keeps a chosen center or right', () => {
    expect(cellAlign('quantity.on_hand', { align: 'center' }, 40)).toBe('center');
    expect(cellAlign('name', { align: 'right' }, 'Widget')).toBe('right');
  });
});
