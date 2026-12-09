import { describe, expect, it } from 'vitest';
import { madeInWaits } from '../madeInWaits';

describe('madeInWaits', () => {
  it('holds + add on a document with no customer', () => {
    expect(madeInWaits('order', { id: 1, customer: null })).toMatch(/customer/);
    expect(madeInWaits('purchase', { id: 1, vendor_id: null })).toMatch(/vendor/);
  });
  it('lets + add go once the party is chosen', () => {
    expect(madeInWaits('order', { id: 1, customer: 5613 })).toBeNull();
    expect(madeInWaits('cash', { id: 1, customer: null, vendor: 7 })).toBeNull();
  });
  it('holds nothing outside a document', () => {
    expect(madeInWaits('action', { id: 1, customer: null })).toBeNull();
    expect(madeInWaits('customer', { id: 1 })).toBeNull();
  });
});
