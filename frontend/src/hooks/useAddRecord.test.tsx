/**
 * Add, for a record its maker is not then shown (Bill, 2026-12-30, Q889: an item is unpublished at 0 and read by
 * production and an admin). The server makes it and says so in `not_published`; the person is told in its words and
 * no page is opened that would read "Record not found". Opening one by its address shows the same sentence.
 */
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { act, renderHook } from '@testing-library/react';

const post = vi.fn();
const get = vi.fn();
vi.mock('@/api/axios', () => ({ default: { post: (...a: any[]) => post(...a), get: (...a: any[]) => get(...a) } }));
vi.mock('@/utils/athenaToken', () => ({ computeAthenaToken: async () => '' }));
const dispatch = vi.fn();
vi.mock('react-redux', () => ({ useDispatch: () => dispatch }));
const ensureWindow = vi.fn();
vi.mock('@/context/WindowManagerContext', () => ({ useWindowManager: () => ({ ensureWindow }) }));

import { useAddRecord } from './useAddRecord';
import { getRecord, RecordNotFound } from '@/api/wcapi';

const WAITING = 'Item 1042 was added and is waiting to be published. Production or an admin fills it in and publishes it.';

beforeEach(() => { post.mockReset(); get.mockReset(); dispatch.mockReset(); ensureWindow.mockReset(); });

describe('Add', () => {
  it('says the item waits to be published and opens no page when its maker is not shown it', async () => {
    post.mockResolvedValue({ data: { data: { id: 7, record: { id: 7, ida: '1042' }, not_published: WAITING } } });
    const { result } = renderHook(() => useAddRecord());
    await act(async () => { await result.current('item'); });
    expect(ensureWindow).not.toHaveBeenCalled();
    expect(dispatch).toHaveBeenCalledTimes(1);
    expect(dispatch.mock.calls[0][0].payload).toMatchObject({ message: WAITING, type: 'info' });
  });

  it('opens the page of a record its maker reads', async () => {
    post.mockResolvedValue({ data: { data: { id: 8, record: { id: 8 } } } });
    const { result } = renderHook(() => useAddRecord());
    await act(async () => { await result.current('item'); });
    expect(ensureWindow).toHaveBeenCalledWith('/item/8', 'item #8');
    expect(dispatch).not.toHaveBeenCalled();
  });
});

describe('getRecord', () => {
  it('carries the server\'s sentence for an item nobody has published', async () => {
    const why = 'Item 1042 is not published yet, so your role is not shown it. Production or an admin publishes it.';
    get.mockResolvedValue({ data: { data: { model_name: 'item', record: null, not_published: why } } });
    const refused = await getRecord('item', 7).catch((e) => e);
    expect(refused).toBeInstanceOf(RecordNotFound);
    expect(refused.why).toBe(why);
    expect(refused.message).toBe(why);
  });

  it('says only that a missing record was not found', async () => {
    get.mockResolvedValue({ data: { data: { model_name: 'item', record: null } } });
    const refused = await getRecord('item', 9).catch((e) => e);
    expect(refused).toBeInstanceOf(RecordNotFound);
    expect(refused.why).toBeUndefined();
  });
});
