/**
 * A number is right-justified where it is typed and where it is shown; a zip, a phone and an id
 * are codes and stay left (Bill, 2026-12-14).
 */
import { describe, expect, it, afterEach } from 'vitest';
import { cleanup, render } from '@testing-library/react';
import { NumberWidget } from './NumberWidget';
import { CurrencyWidget } from './CurrencyWidget';
import { ReadonlyWidget } from './ReadonlyWidget';
import { Field } from '@/components/fields';

const noop = () => {};
afterEach(cleanup);

describe('number fields sit right', () => {
  it('the DataBrowser form gives a number input the right-justified class', () => {
    const { container } = render(<Field type="number" name="quantity" value={4} onChange={noop} />);
    expect(container.querySelector('input[type="number"]')!.className).toContain('db-input--right');
  });
  it('a printed number and a printed amount carry wc-num', () => {
    const n = render(<NumberWidget name="quantity" value={4} onChange={noop} mode="print" />);
    expect(n.container.querySelector('span')!.className).toContain('wc-num');
    const c = render(<CurrencyWidget name="total" value={12.5} onChange={noop} mode="print" />);
    expect(c.container.querySelector('span')!.className).toContain('wc-num');
  });
  it('a read-only number sits right, money served as text included', () => {
    const a = render(<ReadonlyWidget name="quantity.on_hand" value={40} onChange={noop} />);
    expect(a.container.querySelector('span')!.className).toContain('wc-num');
    const b = render(<ReadonlyWidget name="totals.total" value="235,664.00" onChange={noop} />);
    expect(b.container.querySelector('span')!.className).toContain('wc-num');
  });
  it('a read-only code, word or empty value stays left', () => {
    for (const [name, value] of [['zip', 55401], ['id', 1027], ['phone', 6125551212], ['name', 'Widget'], ['quantity.on_hand', null]] as const) {
      const r = render(<ReadonlyWidget name={name} value={value} onChange={noop} />);
      expect(r.container.querySelector('span')!.className).not.toContain('wc-num');
      cleanup();
    }
  });
});
