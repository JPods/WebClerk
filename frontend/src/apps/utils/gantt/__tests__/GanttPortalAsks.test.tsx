/**
 * What the Gantt page asks as it opens for a vendor's or a manufacturer's login (browser walk 2026-12-31, defect
 * 34): the active projects, and no more until a project is chosen (then that project, its Actions, and the login's
 * own chart settings). Every request goes through the one client (api/axios) and is recorded here; the backend test
 * tests/test_a_reps_kanban_and_gantt_open.py makes these as each role and holds that none is refused.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';

let user: any = null;
const asked: Array<[string, string, any]> = [];
const answer = (url: string) => {
  if (/\/wcapi\/project\/$/.test(url)) return { data: { data: { results: [{ id: 7, name: 'Lists the login', is_active: true, status: 'open' }], total: 1 } } };
  return { data: { data: { results: [], records: [], total: 0 } } };
};
vi.mock('@/api/axios', () => {
  const client = {
    get: (url: string, config?: any) => { asked.push(['GET', url, config?.params]); return Promise.resolve(answer(url)); },
    post: (url: string, body?: any) => { asked.push(['POST', url, body]); return Promise.resolve(answer(url)); },
    put: (url: string, body?: any) => { asked.push(['PUT', url, body]); return Promise.resolve(answer(url)); },
    delete: (url: string) => { asked.push(['DELETE', url, undefined]); return Promise.resolve(answer(url)); },
    interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } },
    defaults: { headers: { common: {} } },
  };
  return { default: client, apiClient: client };
});
vi.mock('@/store/hooks', () => ({ useAppSelector: (f: any) => f({ auth: { user }, company: {} }), useAppDispatch: () => vi.fn() }));
vi.mock('react-redux', async (original) => ({
  ...(await original() as object), useDispatch: () => vi.fn(), useSelector: (f: any) => f({ auth: { user }, company: {} }),
}));

import UnifiedGanttPage from '../UnifiedGanttPage';
import { WindowManagerProvider } from '@/context/WindowManagerContext';

beforeEach(() => { asked.length = 0; sessionStorage.clear(); localStorage.clear(); });

describe('what the Gantt page asks as it opens', () => {
  it.each(['vendor', 'manufacturer'])('a %s login asks for its projects and nothing else, and changes nothing', async (role) => {
    user = { id: 9, is_portal: true, role, roles: [role] };
    render(<MemoryRouter><WindowManagerProvider><UnifiedGanttPage /></WindowManagerProvider></MemoryRouter>);
    await waitFor(() => expect(asked.some(([, url]) => url === '/wcapi/project/')).toBe(true));
    await new Promise(r => setTimeout(r, 300));
    expect(asked).toEqual([['GET', '/wcapi/project/', { is_active: true, limit: 500 }]]);
  });
});
