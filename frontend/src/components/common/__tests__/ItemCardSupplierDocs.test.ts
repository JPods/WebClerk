import { describe, it, expect } from 'vitest';
import { supplierHref } from '../ItemCard';

describe('supplier document links (Bill, 2026-11-29)', () => {
  it('opens a web address', () => {
    expect(supplierHref({ url: 'https://library.example.com/u/documents/a.pdf' })).toBe('https://library.example.com/u/documents/a.pdf');
  });
  it('never makes a link of a script or a file path', () => {
    expect(supplierHref({ url: 'javascript:alert(1)' })).toBeNull();
    expect(supplierHref({ source: '/srv/supplier/a.pdf' })).toBeNull();
  });
});
