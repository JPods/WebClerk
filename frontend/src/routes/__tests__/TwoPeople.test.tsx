/** One browser, two people, no reload. Sue's unsaved edits are not Sam's to see: Undo outlived the sign-out and put them
 *  in front of Sam, with the record's hold in Sam's name (live test 2027-01-01). The router, the sign-in page, the store
 *  and the api client are the real ones; only the server's answers and the heavy pages are stood in for. */
import { StrictMode } from 'react';
import { Provider } from 'react-redux';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';

vi.mock('@/context/SidebarContext', () => ({ SidebarProvider: ({ children }: any) => <>{children}</>,
  useSidebar: () => ({ isExpanded: true, isHovered: false, isMobileOpen: false, isVisible: true, toggleVisibility: () => undefined }) }));
vi.mock('@/layout/AppSidebar', () => ({ default: () => null }));
vi.mock('@/layout/Backdrop', () => ({ default: () => null }));
vi.mock('react-router-dom', () => import('react-router'));        // one router, as the browser has
vi.mock('@/icons', () => ({ GridIcon: () => null, EyeIcon: () => null, EyeCloseIcon: () => null }));
vi.mock('@/components/common/DemoEmail', () => ({ DemoEmailButton: () => null, DemoEmailPanel: () => null }));
vi.mock('@/components/common/UnsentEmails', () => ({ UnsentEmailsButton: () => null, UnsentEmailsPanel: () => null }));
vi.mock('@/components/common/HelpMenu', () => ({ default: () => null }));
vi.mock('@/components/header/TaskManagerIndicator', () => ({ default: () => null }));
vi.mock('@/components/DataSetBadge', () => ({ DataSetBadge: () => null }));
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({ hasModelAccess: () => true, canViewField: () => true, canEditField: () => true, getModelPermissions: () => null }) }));
vi.mock('@/hooks/useModelBehaviors', () => ({ useModelBehaviors: () => ({}) }));
const LAYOUT = vi.hoisted(() => ({ layout: { model: 'action', family: 'org', sections: [{ type: 'header', columns: [] }], edit_rules: {} }, loading: false, error: null, invalidate: () => {} }));
vi.mock('@/hooks/useDetailLayout', () => ({ useDetailLayout: () => LAYOUT }));
vi.mock('@/apps/transactions/components/detail/HeaderRenderer', () => ({ default: ({ onChange, data }: any) => <input aria-label={`name of ${data.id}`} value={data.name} onChange={(e) => onChange('name', e.target.value)} /> }));
vi.mock('@/components/common/DetailToolbar', () => ({ default: () => null, DetailToolbar: () => null }));
vi.mock('@/pages/admin/DataBrowser', () => ({ default: () => <p>a list</p> }));
vi.mock('@/pages/Dashboard/DDCardDashboard', () => ({ default: () => <p>the dashboard</p> }));

import { store } from '@/store';
import { apiClient, authClient } from '@/api/axios';
import AuthInitializer from '@/components/common/AuthInitializer';
import { WindowManagerProvider, useWindowManager } from '@/context/WindowManagerContext';
import { clock, clockState } from '@/components/clock/clock';
import { windowChannel } from '@/utils/windowChannel';
import { AppWrapper } from '@/components/common/PageMeta';
import Router from '../Router';

const PEOPLE: Record<string, any> = Object.fromEntries([['sue', 5], ['sam', 6]].map(([name, id]) =>
  [name, { id, email: `${name}@staff.test`, name_first: name, role: 'admin', roles: ['admin'], is_staff: true, config: { ui: { detail: { auto_edit: true } } } }]));
let cookie: string | null;          // whose session the browser holds
let expired: boolean;               // the access token is refused
const asked: string[] = [];
const answer = (config: any, status: number, data: any) => {
  const response = { status, statusText: '', data, headers: {}, config };
  return status < 400 ? Promise.resolve(response) : Promise.reject(Object.assign(new Error(`status ${status}`), { isAxiosError: true, config, response }));
};
const server = async (config: any) => {
  const url = String(config.url);
  asked.push(`${cookie}: ${url}`);
  if (url.includes('token_refresh')) return cookie ? answer(config, 200, { data: { access: `token of ${cookie}` } }) : answer(config, 401, {});
  if (url.includes('/logout')) { cookie = null; return answer(config, 200, {}); }
  if (url.includes('/login') || url.includes('/signin')) {
    cookie = String(JSON.parse(config.data).email).split('@')[0];
    return answer(config, 200, { data: { access: `token of ${cookie}`, user: PEOPLE[cookie] } });
  }
  if (expired) return answer(config, 401, {});
  if (url.includes('/clock_in/')) return answer(config, 409, { message: 'Another clock is running.', error: { code: 'clock_running', details: { running: [{ id: 1, action: 'work of Sue' }] } } });
  if (url.includes('/wcapi/me')) return answer(config, 200, { data: PEOPLE[cookie!] });
  const record = /\/wcapi\/action\/(\d+)\/$/.exec(url);
  if (record) return answer(config, 200, { data: { record: { id: Number(record[1]), version: 1, name: 'stored' }, may_edit: true } });
  return answer(config, 200, { data: { results: [] } });
};
apiClient.defaults.adapter = server;
authClient.defaults.adapter = server;

let manager: ReturnType<typeof useWindowManager>;
const Manager = () => { manager = useWindowManager(); return null; };
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 40)); });
const field = async () => (await screen.findAllByLabelText('name of 7'))[0] as HTMLInputElement;
const open = (path: string) => act(() => manager.ensureWindow(path, path));
const close = (path: string) => fireEvent.click(screen.getByTitle(path).parentElement!.querySelector('[title="Close"]')!);
const signIn = async (name: string) => {
  fireEvent.change(await screen.findByPlaceholderText('email'), { target: { value: `${name}@staff.test` } });
  fireEvent.change(screen.getByPlaceholderText('password'), { target: { value: 'Passw0rd!x' } });
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Sign in' })); });
  await screen.findByText('the dashboard');
  await settle();
};
const sueTypes = async () => {
  await signIn('sue');
  open('/action/7');
  fireEvent.change(await field(), { target: { value: 'private to Sue' } });
  await waitFor(async () => expect((await field()).value).toBe('private to Sue'));
};
const everywhere = () => `${document.body.textContent} ${[...document.querySelectorAll('input')].map((i) => i.value).join(' ')}`;

beforeEach(async () => {
  cookie = null; expired = false; asked.length = 0;
  window.history.replaceState(null, '', '/login');
  render(<StrictMode><AppWrapper><Provider store={store}><WindowManagerProvider><AuthInitializer /><Manager /><Router /></WindowManagerProvider></Provider></AppWrapper></StrictMode>);
  await settle();
});
afterEach(async () => { cookie = null; cleanup(); await settle(); });

/** Nothing of Sue's is offered or kept: not at the sign-in page, and not on the record as Sam opens it. */
const nothingOfSueForSam = async () => {
  await screen.findByPlaceholderText('email');
  await settle();
  expect(screen.queryByText('Undo')).toBeNull();
  expect(store.getState().toast.open).toBe(false);
  expect(manager.windows).toEqual([]);
  await signIn('sam');
  expect(manager.windows.map((w) => w.path)).toEqual(['/dashboard']);
  expect(asked.filter((a) => a.startsWith('sam') && a.includes('hold'))).toEqual([]);
  open('/action/7');
  await settle();
  expect((await field()).value).toBe('stored');
  expect(everywhere()).not.toContain('private to Sue');
};

it('Sue closes the record by its x and signs out: no Undo, and Sam sees the record as stored', async () => {
  await sueTypes();
  close('/action/7');
  await screen.findByText('Undo');
  await act(async () => { fireEvent.click(screen.getByTitle('Sign out')); });
  await nothingOfSueForSam();
});

it('Sue signs out with the edits still on the record', async () => {
  await sueTypes();
  await act(async () => { fireEvent.click(screen.getByTitle('Sign out')); });
  await nothingOfSueForSam();
});

it('Sue\'s session has ended and the refresh is refused', async () => {
  await sueTypes();
  close('/action/7');
  await screen.findByText('Undo');
  cookie = null; expired = true;
  await act(async () => { await apiClient.get('/wcapi/action/8/').catch(() => undefined); });
  expired = false;
  await nothingOfSueForSam();
});

it.each([['the session ended', null], ['Sam signed in', 6]])('in another tab %s', async (_what, person) => {
  await sueTypes();
  close('/action/7');
  await screen.findByText('Undo');
  const other = new BroadcastChannel('wc3-databrowser');
  cookie = person ? 'sam' : null;
  await act(async () => { other.postMessage({ type: 'person-changed', data: person, source: 'the other tab' }); await new Promise((r) => setTimeout(r, 60)); });
  other.close();
  await nothingOfSueForSam();
});

it('the same person signing in again in another tab takes nothing away', async () => {
  await sueTypes();
  const other = new BroadcastChannel('wc3-databrowser');
  await act(async () => { other.postMessage({ type: 'person-changed', data: 5, source: 'the other tab' }); await new Promise((r) => setTimeout(r, 60)); });
  other.close();
  expect((await field()).value).toBe('private to Sue');
});

it('signing in and out is told to the other tabs', async () => {
  const told: unknown[] = [];
  const stop = windowChannel.on('person-changed', (m) => told.push(m.data));
  await signIn('sue');
  await act(async () => { fireEvent.click(screen.getByTitle('Sign out')); });
  await screen.findByPlaceholderText('email');
  stop();
  expect(told).toEqual([5, null]);
});

it('an issue half typed, and a clock question waiting, go with Sue', async () => {
  await signIn('sue');
  fireEvent.click(screen.getByTitle('Report an issue'));
  fireEvent.change(document.querySelector('textarea')!, { target: { value: 'private to Sue' } });
  await act(async () => { await clock('clock_in', 7); });
  expect(clockState().question).toBeTruthy();
  await act(async () => { fireEvent.click(screen.getByTitle('Sign out')); });
  await screen.findByPlaceholderText('email');
  await signIn('sam');
  expect([...document.querySelectorAll('textarea')].map((t) => t.value)).not.toContain('private to Sue');
  expect(clockState().question).toBeNull();
});
