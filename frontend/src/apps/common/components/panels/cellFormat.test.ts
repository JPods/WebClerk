import { describe, expect, it } from 'vitest';
import { formatCell, recordLinkHref } from './cellFormat';
import { formatField } from '@/utils/fieldFormatters';
import { formatValue } from '@/components/print/UniversalPrint';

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

describe('a percent is shown as it is stored', () => {
  it('half a percent is not fifty, and a quarter is not dropped', () => {
    expect(formatCell(0.5, 'tax_rate_sales', { format: 'percent' })).toBe('0.5%');
    expect(formatCell(7.25, 'tax_rate_sales', { format: 'percent' })).toBe('7.25%');
    expect(formatCell(8, 'tax_rate_sales', { format: 'percent' })).toBe('8.0%');
    expect(formatField(0.5, 'percent')).toBe('0.5%');
    expect(formatValue(7.25, 'percent')).toBe('7.25%');
  });
});

describe('recordLinkHref — a record_link cell opens the record its row names', () => {
  const link = { type: 'record_link', model_field: 'target_model', id_field: 'record_id' };
  it('leads to the record alone in its list, opened', () => {
    expect(recordLinkHref({ target_model: 'phone', record_id: 12 }, link)).toBe('/db/phone?id__in=12&id=12');
    expect(recordLinkHref({ target_model: 'address', record_id: '7' }, link)).toBe('/db/address?id__in=7&id=7');
  });
  it('reads the model and the id down a path, for any layout', () => {
    const nested = { type: 'record_link', model_field: 'config.about.model', id_field: 'config.about.id' };
    expect(recordLinkHref({ config: { about: { model: 'order_line', id: 3 } } }, nested)).toBe('/db/order_line?id__in=3&id=3');
  });
  it('keeps to the base path the app is served under', () => {
    expect(recordLinkHref({ target_model: 'phone', record_id: 12 }, link, '/wc')).toBe('/wc/db/phone?id__in=12&id=12');
    expect(recordLinkHref({ target_model: 'phone', record_id: 12 }, link, '/wc/')).toBe('/wc/db/phone?id__in=12&id=12');
  });
  it('is no link when the row names no record, or the behavior is not a record_link', () => {
    expect(recordLinkHref({ target_model: '', record_id: 12 }, link)).toBeNull();
    expect(recordLinkHref({ target_model: 'phone', record_id: null }, link)).toBeNull();
    expect(recordLinkHref({ target_model: 'phone', record_id: 0 }, link)).toBeNull();
    expect(recordLinkHref({ target_model: 'phone', record_id: 12 }, { type: 'text' })).toBeNull();
    expect(recordLinkHref({ target_model: 'phone', record_id: 12 }, { type: 'record_link' })).toBeNull();
    expect(recordLinkHref({ target_model: 'phone', record_id: 12 }, undefined)).toBeNull();
  });
  it('puts nothing but a model key and a whole number in the address', () => {
    expect(recordLinkHref({ target_model: '../admin', record_id: 12 }, link)).toBeNull();
    expect(recordLinkHref({ target_model: 'phone?x=1', record_id: 12 }, link)).toBeNull();
    expect(recordLinkHref({ target_model: 'phone', record_id: '12&x=1' }, link)).toBeNull();
    expect(recordLinkHref({ target_model: 'phone', record_id: 1.5 }, link)).toBeNull();
  });
});
