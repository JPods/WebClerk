import { describe, it, expect } from 'vitest';
import { cellAlign } from './cellFormat';

describe('cellAlign: a number is right-justified (Bill, 2026-11-28)', () => {
  it('rights a numeric column with no alignment', () => {
    expect(cellAlign('price.retail', {}, 12.5)).toBe('right');
  });
  it('rights a numeric column whose layout carries the old default left', () => {
    expect(cellAlign('quantity.on_hand', { align: 'left' }, 40)).toBe('right');
  });
  it('rights a leaf under a number branch though money is served as text', () => {
    expect(cellAlign('price.retail', { align: 'left' }, '14.95')).toBe('right');
    expect(cellAlign('totals.margin', {}, undefined)).toBe('right');
    expect(cellAlign('refs.links.action', { align: 'left' }, undefined)).toBe('left');
  });
  it('keeps left on text', () => {
    expect(cellAlign('name', { align: 'left' }, 'Widget')).toBe('left');
  });
  it('keeps a code left though its value is a number (Bill, 2026-12-14)', () => {
    expect(cellAlign('zip', {}, 55401)).toBe('left');
    expect(cellAlign('addresses.ship.zip', { type: 'zip' }, 55401)).toBe('left');
    expect(cellAlign('phones.main.number', {}, 6125551212)).toBe('left');
    expect(cellAlign('phone', { type: 'phone' }, 6125551212)).toBe('left');
    expect(cellAlign('id', {}, 1027)).toBe('left');
    expect(cellAlign('contact_id', {}, 8)).toBe('left');
    expect(cellAlign('part_number', {}, 440012)).toBe('left');
  });
  it('still rights a count whose name only resembles a code', () => {
    expect(cellAlign('line_number', {}, 3)).toBe('right');
    expect(cellAlign('quantity.number', {}, 3)).toBe('right');
  });
  it('keeps a chosen center or right', () => {
    expect(cellAlign('quantity.on_hand', { align: 'center' }, 40)).toBe('center');
    expect(cellAlign('name', { align: 'right' }, 'Widget')).toBe('right');
  });
});
