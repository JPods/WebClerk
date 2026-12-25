import { expect, it } from 'vitest';
import { safeHref } from './safeHref';

it('keeps a web page, a mail or phone address, and a path on this site', () => {
  for (const address of ['https://example.com/a', 'http://example.com', 'mailto:a@example.com', 'tel:555', '/parade?x=1'])
    expect(safeHref(address)).toBe(address);
});
it('is not a link for any other scheme, however it is written, or for no address', () => {
  for (const address of ['javascript:void 0', ' JavaScript:void 0', 'java\nscript:void 0', 'data:text/plain,x', 'file:///x', '', null, 5])
    expect(safeHref(address)).toBeUndefined();
});
