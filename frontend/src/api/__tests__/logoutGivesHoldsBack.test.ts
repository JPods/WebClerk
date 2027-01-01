/** Sign-out gives the open records back first: sent after it, the release was refused (401) and the next person read
 *  that this one was still editing (live test 2026-12-31). */
import { beforeEach, expect, it, vi } from 'vitest';

const order: string[] = [];
vi.mock('../../hooks/useEditHold', () => ({ giveBackHolds: async () => { await Promise.resolve(); order.push('holds given back'); } }));
vi.mock('../axios', () => ({ default: {}, persistTokens: () => {}, clearTokens: () => {}, tellOtherTabs: () => {},
  resetClientState: () => order.push('token cleared'),
  authClient: { post: async (url: string) => { order.push(url); return { data: {} }; } } }));
vi.mock('../../store', () => ({ store: { dispatch: () => {} } }));
import { logout } from '../auth';

beforeEach(() => { order.length = 0; });

it('the holds are given back before the sign-out is sent', async () => {
  await logout();
  expect(order).toEqual(['holds given back', '/wcapi/logout/', 'token cleared']);
});
