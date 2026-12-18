/** Every save and every new record carries Athena's signature over the text sent (2026-12-18):
 *  the server tells Alice of unsigned saves, so a page that forgot to sign would raise the alert. */
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { put, post, sign } = vi.hoisted(() => ({ put: vi.fn(), post: vi.fn(), sign: vi.fn() }));
vi.mock('../axios', () => ({ apiClient: { put, post, get: vi.fn() }, default: { put, post, get: vi.fn() } }));
vi.mock('../../utils/athenaToken', () => ({ computeAthenaToken: sign }));

import { newRecord, wcapiSave } from '../wcapi';

beforeEach(() => {
  [put, post, sign].forEach((f) => f.mockReset());
  put.mockResolvedValue({ data: { data: {} } });
  post.mockResolvedValue({ data: { data: { id: 1, record: {} } } });
  sign.mockImplementation(async (text: string) => `signed:${text}`);
});

describe('saves are signed', () => {
  it('signs a save over its body', async () => {
    await wcapiSave('workorder', { kind: 'count' }, 7);
    expect(put).toHaveBeenCalledWith('/wcapi/workorder/7/', { kind: 'count' },
      { headers: { 'X-Athena-Validated': 'signed:{"kind":"count"}' } });
  });
  it('signs a new record', async () => {
    await newRecord('order');
    expect(post.mock.calls[0][2]).toEqual({ headers: { 'X-Athena-Validated': 'signed:{}' } });
  });
  it('sends without one when there is no key', async () => {
    sign.mockResolvedValue(null);
    await wcapiSave('workorder', { kind: 'count' }, 7);
    expect(put.mock.calls[0][2]).toBeUndefined();
  });
});
