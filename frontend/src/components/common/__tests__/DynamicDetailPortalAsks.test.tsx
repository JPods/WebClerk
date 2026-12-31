/**
 * A card of the Kanban board opens in a window drawn by DynamicDetail. For a vendor's or a manufacturer's login the
 * window asks for nothing its role is refused. A portal login is refused the form report of the model, the list of
 * the company's staff and the time clocked (each 400 field_not_viewable), so its window asks for none of them: it is
 * drawn from the layout the component carries, and has no time clock (browser walk 2026-12-31, defect 34). A staff
 * login asks for each as before.
 *
 * Every request the window makes goes through the one client (api/axios); they are recorded here, and the backend
 * test tests/test_a_reps_kanban_and_gantt_open.py makes the same ones as each role.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';

let user: any = null;
const asked: Array<[string, string, any]> = [];
const record = { id: 5, version: 1, status: 'open', action: { en: 'Lists the login' }, refs: { links: {} }, may_edit: false };
const answer = (url: string) => {
  if (/\/wcapi\/action\/5\/?$/.test(url)) return { data: { data: { record, ...record } } };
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

import { DynamicDetail } from '../DynamicDetail';
import { WindowManagerProvider } from '@/context/WindowManagerContext';

const card = () => render(<MemoryRouter><WindowManagerProvider><DynamicDetail modelName="action" recordId={5} hideToolbar /></WindowManagerProvider></MemoryRouter>);

const reportAsks = () => asked.filter(([, url]) => url.includes('/wcapi/report'));
const opened = () => waitFor(() => expect(asked.some(([, url]) => /\/wcapi\/action\/5\/?$/.test(url))).toBe(true));

beforeEach(() => { asked.length = 0; sessionStorage.clear(); });

describe('what an Action card\'s window asks as it opens', () => {
  it.each(['vendor', 'manufacturer'])('a %s login is not asked for the form report, and asks for no hold', async (role) => {
    user = { id: 9, is_portal: true, role, roles: [role] };
    card();
    await opened();
    await new Promise(r => setTimeout(r, 50));
    expect(reportAsks()).toEqual([]);
    expect(asked.filter(([method]) => method !== 'GET')).toEqual([]);
    // The whole of what it asked: the backend test makes these as the role.
    expect(asked).toEqual(expect.arrayContaining([
      ['GET', '/wcapi/_model_list/', undefined],
      ['GET', '/wcapi/action/5/', undefined],
      ['GET', '/wcapi/setting/', { parent_model: 'action', purpose: 'wc:model', limit: 1 }],
      ['GET', '/wcapi/project/', { status__in: 'open,in-progress', limit: 5 }],
    ]));
    expect([...new Set(asked.map(([method, url]) => `${method} ${url}`))].sort()).toEqual([
      'GET /wcapi/_model_list/', 'GET /wcapi/action/5/', 'GET /wcapi/project/', 'GET /wcapi/setting/',
    ]);
  });

  it('a staff login asks for the form report as before', async () => {
    user = { id: 3, is_portal: false, role: 'sales', roles: ['sales'] };
    card();
    await opened();
    await waitFor(() => expect(reportAsks().length).toBe(1));
    await waitFor(() => expect(asked.some(([, url]) => url.includes('/wcapi/time_entry'))).toBe(true));
    expect(asked.some(([, url, params]) => url.includes('/wcapi/contact') && params?.is_staff)).toBe(true);
    expect(reportAsks()[0][2]).toEqual({ target_model: 'action', output_type: 'screen', category: 'form', is_active: true, limit: 1 });
  });
});
