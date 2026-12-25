/** A print that fails shows its reason in the window it opened (2026-12-20): it was left blank. */
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

const post = vi.fn();
vi.mock('@/api/axios', () => ({ default: { post: (...a: any[]) => post(...a) } }));
vi.mock('@/api/wcapi', () => ({ getRecords: async () => ({ results: [] }), manageAction: vi.fn(async () => ({})), recordPath: () => '/x/' }));
import { SHIPPED_FORMATTING } from '@/utils/formatting';
import { openUniversalPrint } from './UniversalPrint';

const print = vi.fn();
let wrote = '';
let page: Document;
beforeEach(() => {
  vi.useFakeTimers(); print.mockReset(); wrote = '';
  vi.spyOn(window, 'open').mockReturnValue({ print,
    document: { open: () => { wrote = ''; }, write: (h: string) => { wrote += h; },
      close: () => { page = new DOMParser().parseFromString(wrote, 'text/html'); },
      querySelector: (s: string) => page.querySelector(s), querySelectorAll: (s: string) => page.querySelectorAll(s) } } as any);
});
afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); });
const form = (field: string) => ({ model: 'order', title: 'Slip', sections: [
  { type: 'line_items', columns: [{ field }] }] }) as any;
const go = async (layout: any) => {
  await openUniversalPrint({ id: 5, lines: [] }, {}, layout, { formatting: SHIPPED_FORMATTING }); vi.runAllTimers();
};

it('prints what it made', async () => {
  await go(form('item.description'));
  expect(wrote).toContain('SLIP');
  expect(print).toHaveBeenCalledTimes(1);
});
it("shows the server's refusal, escaped, and does not print it", async () => {
  post.mockRejectedValue({ response: { data: { message: 'order 5 <is> locked' } } });
  await go(form('quantity.packed'));
  expect(wrote).toContain('Did not print');
  expect(wrote).toContain('order 5 &lt;is&gt; locked');
  expect(print).not.toHaveBeenCalled();
});
it('shows an error thrown while drawing the form', async () => {
  await go({ model: 'order', title: 'Slip', sections: [{ type: 'line_items' }] });
  expect(wrote).toContain('Did not print');
});
it('a blocked window is an error, not silence', async () => {
  vi.mocked(window.open).mockReturnValue(null);
  await expect(go(form('item.description'))).rejects.toThrow('blocked the print window');
});
it('the page holds no script or handler; its button and its logo are wired from here', async () => {
  await go({ ...form('item.description'), sections: [{ type: 'company_header' }, ...form('item.description').sections] });
  expect(wrote).not.toMatch(/<script|\son\w+=/i);
  print.mockClear();
  page.querySelector<HTMLButtonElement>('.up-print-btn')!.click();
  expect(print).toHaveBeenCalledTimes(1);
  const logo = page.querySelector<HTMLImageElement>('.up-logo')!;
  logo.dispatchEvent(new Event('error'));
  expect(logo.style.display).toBe('none');
});
