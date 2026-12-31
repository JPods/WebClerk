/**
 * useEditHold — one hold per mount. React's StrictMode mounts, unmounts and remounts every effect in
 * development; the hook used to send hold, release, hold, three requests the server may run in any
 * order on its threads, so a late release could drop the hold the form believes it has (allie-25
 * audit, 2026-11-25).
 */
import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';
import { act, cleanup, renderHook } from '@testing-library/react';

const post = vi.fn();
vi.mock('@/api/axios', () => ({ default: { post: (...a: any[]) => post(...a) } }));

import { giveBackHolds, useEditHold } from './useEditHold';

const mine = { data: { data: { result: { mine: true, holder: { contact_id: 1, name: 'Bill James' }, until: '2026-11-26T15:00:00Z', minutes: 15 } } } };
const calls = () => post.mock.calls.map(([url]) => url as string);
// The option, not a <StrictMode> wrapper: as a renderHook wrapper it does not double the effects.
const strict = { reactStrictMode: true } as const;

beforeEach(() => {
  vi.useFakeTimers();
  post.mockReset();
  post.mockResolvedValue(mine);
});
// Unmount and flush the deferred release here, so no test's release lands in the next test.
afterEach(async () => {
  cleanup();
  await act(async () => { await vi.runOnlyPendingTimersAsync(); });
  vi.useRealTimers();
});

describe('useEditHold', () => {
  it('takes one hold per mount under StrictMode and sends no release while the form is open', async () => {
    renderHook(() => useEditHold('order', 188), strict);
    await act(async () => { await vi.runOnlyPendingTimersAsync(); });
    expect(calls()).toEqual(['/wcapi/order/188/hold/']);
  });

  it('gives the hold back once when the form closes', async () => {
    const hook = renderHook(() => useEditHold('order', 188), strict);
    await act(async () => { await vi.runOnlyPendingTimersAsync(); });
    hook.unmount();
    await act(async () => { await vi.runOnlyPendingTimersAsync(); });
    expect(calls()).toEqual(['/wcapi/order/188/hold/', '/wcapi/order/188/release/']);
  });

  it('moving to another record takes the new hold before giving the old one back', async () => {
    const hook = renderHook(({ id }) => useEditHold('order', id), { ...strict, initialProps: { id: 188 } });
    await act(async () => { await vi.runOnlyPendingTimersAsync(); });
    hook.rerender({ id: 189 });
    await act(async () => { await vi.runOnlyPendingTimersAsync(); });
    expect(calls()).toEqual(['/wcapi/order/188/hold/', '/wcapi/order/189/hold/', '/wcapi/order/188/release/']);
  });

  it("leaving a record, then the next record's cleanup before the first release fires, gives both back", async () => {
    const hook = renderHook(({ id }) => useEditHold('order', id), { ...strict, initialProps: { id: 188 } });
    await act(async () => { await vi.runOnlyPendingTimersAsync(); });
    hook.rerender({ id: 189 });                 // 188's release is waiting
    hook.unmount();                             // 189's cleanup runs before it fires
    await act(async () => { await vi.runOnlyPendingTimersAsync(); });
    expect(calls()).toEqual(['/wcapi/order/188/hold/', '/wcapi/order/189/hold/',
      '/wcapi/order/188/release/', '/wcapi/order/189/release/']);
  });

  it('back to the first record before its release fires: takes it again and never releases it', async () => {
    const hook = renderHook(({ id }) => useEditHold('order', id), { ...strict, initialProps: { id: 188 } });
    await act(async () => { await vi.runOnlyPendingTimersAsync(); });
    hook.rerender({ id: 189 });
    hook.rerender({ id: 188 });                 // the server moved the hold to 189; 188 is taken again
    await act(async () => { await vi.runOnlyPendingTimersAsync(); });
    expect(calls()).toEqual(['/wcapi/order/188/hold/', '/wcapi/order/189/hold/',
      '/wcapi/order/188/hold/', '/wcapi/order/189/release/']);
  });

  it('takes no hold without a record', async () => {
    renderHook(() => useEditHold('order', null), strict);
    await act(async () => { await vi.runOnlyPendingTimersAsync(); });
    expect(calls()).toEqual([]);
  });

  it('going to another page gives the hold back, and coming back takes it again', async () => {
    const hook = renderHook(({ present }) => useEditHold('invoice', 183, present), { ...strict, initialProps: { present: true } });
    await act(async () => { await vi.runOnlyPendingTimersAsync(); });
    hook.rerender({ present: false });          // the side menu opened another page: this window is behind
    await act(async () => { await vi.runOnlyPendingTimersAsync(); });
    expect(calls()).toEqual(['/wcapi/invoice/183/hold/', '/wcapi/invoice/183/release/']);
    hook.rerender({ present: true });
    await act(async () => { await vi.runOnlyPendingTimersAsync(); });
    expect(calls()).toEqual(['/wcapi/invoice/183/hold/', '/wcapi/invoice/183/release/', '/wcapi/invoice/183/hold/']);
  });

  it('leaving the page itself (address bar, reload, tab closed) sends the release so that it outlives the page', async () => {
    renderHook(() => useEditHold('invoice', 183), strict);
    await act(async () => { await vi.runOnlyPendingTimersAsync(); });
    window.dispatchEvent(new Event('pagehide'));
    expect(post.mock.calls[post.mock.calls.length - 1]).toEqual(['/wcapi/invoice/183/release/', {}, { adapter: 'fetch', fetchOptions: { keepalive: true } }]);
  });

  it('a record the person is not in sends nothing as the page goes', async () => {
    renderHook(() => useEditHold('invoice', 183, false), strict);
    await act(async () => { await vi.runOnlyPendingTimersAsync(); });
    window.dispatchEvent(new Event('pagehide'));
    expect(calls()).toEqual([]);
  });

  // Browser walk 2026-12-30, defect 26: a rep reads an invoice and may not change it. The hold is refused (403), and
  // leaving sent a release that was refused the same way.
  it('sends no release for a hold the server refused', async () => {
    post.mockRejectedValue({ response: { status: 403, data: { error: { code: 'edit_not_permitted' } } } });
    const hook = renderHook(() => useEditHold('invoice', 152), strict);
    await act(async () => { await vi.runOnlyPendingTimersAsync(); });
    hook.unmount();
    await act(async () => { await vi.runOnlyPendingTimersAsync(); });
    expect(calls()).toEqual(['/wcapi/invoice/152/hold/']);
  });

  it('sends no release for a record another person holds', async () => {
    post.mockResolvedValue({ data: { data: { result: { mine: false, holder: { contact_id: 2, name: 'Ann' }, until: '2026-11-26T15:00:00Z', minutes: 15 } } } });
    const hook = renderHook(() => useEditHold('invoice', 152), strict);
    await act(async () => { await vi.runOnlyPendingTimersAsync(); });
    hook.unmount();
    await act(async () => { await vi.runOnlyPendingTimersAsync(); });
    expect(calls().filter((url) => url.endsWith('/release/'))).toEqual([]);
  });

  it('left before the hold was answered: it is given back once the answer comes', async () => {
    let answer: (value: unknown) => void = () => undefined;
    post.mockImplementation((url: string) => (url.endsWith('/hold/') ? new Promise((resolve) => { answer = resolve; }) : Promise.resolve({})));
    const hook = renderHook(() => useEditHold('order', 188));
    hook.unmount();
    await act(async () => { await vi.runOnlyPendingTimersAsync(); });
    expect(calls()).toEqual(['/wcapi/order/188/hold/']);
    await act(async () => { answer(mine); await vi.runOnlyPendingTimersAsync(); });
    expect(calls()).toEqual(['/wcapi/order/188/hold/', '/wcapi/order/188/release/']);
  });

  // Browser walk 2026-12-30, defect 31: after Delete on a record's own page the closing form gave back the hold of
  // a record that was gone, and the answer was 404 "Record not found".
  it('sends no release for a record that was deleted', async () => {
    const hook = renderHook(() => useEditHold('invoice', 171), strict);
    await act(async () => { await vi.runOnlyPendingTimersAsync(); });
    act(() => hook.result.current.forget());
    hook.unmount();
    await act(async () => { await vi.runOnlyPendingTimersAsync(); });
    expect(calls()).toEqual(['/wcapi/invoice/171/hold/']);
  });
});

// Live test 2026-12-31: the release went after the sign-out, was refused (401), and the record stayed held.
describe('giveBackHolds, before a sign-out', () => {
  it('releases every open record, and closing the forms after it sends no second release', async () => {
    const order = renderHook(() => useEditHold('order', 188), strict);
    const quote = renderHook(() => useEditHold('quote', 212), strict);
    await act(async () => { await vi.runOnlyPendingTimersAsync(); });
    await act(() => giveBackHolds());
    const releases = ['/wcapi/order/188/release/', '/wcapi/quote/212/release/'];
    expect(calls().filter((url) => url.endsWith('/release/'))).toEqual(releases);
    order.unmount(); quote.unmount();
    await act(async () => { await vi.runOnlyPendingTimersAsync(); });
    expect(calls().filter((url) => url.endsWith('/release/'))).toEqual(releases);
  });

  it('a hold still being asked for is given back once it is granted', async () => {
    let grant: (answer: unknown) => void = () => {};
    post.mockImplementationOnce(() => new Promise((resolve) => { grant = resolve; }));
    renderHook(() => useEditHold('order', 188));
    const done = giveBackHolds();
    grant(mine);
    await act(() => done);
    expect(calls()).toEqual(['/wcapi/order/188/hold/', '/wcapi/order/188/release/']);
  });

  it('a refused release does not stop the sign-out', async () => {
    renderHook(() => useEditHold('order', 188));
    await act(async () => { await vi.runOnlyPendingTimersAsync(); });
    post.mockRejectedValueOnce(new Error('500'));
    await act(() => giveBackHolds());
  });

  it('a release that never answers is waited for three seconds', async () => {
    renderHook(() => useEditHold('order', 188));
    await act(async () => { await vi.runOnlyPendingTimersAsync(); });
    post.mockImplementationOnce(() => new Promise(() => {}));
    let done = false;
    const waiting = giveBackHolds().then(() => { done = true; });
    await act(async () => { await vi.advanceTimersByTimeAsync(2_900); });
    expect(done).toBe(false);
    await act(async () => { await vi.advanceTimersByTimeAsync(200); });
    await waiting;
    expect(done).toBe(true);
  });
});
