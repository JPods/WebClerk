/** /json-tree: a tab under the WebClerk title bar for staff (Bill, 2027-01-01), the page alone for anyone else. The
 *  router, the store, the side menu and the api client are the real ones; the server's answers are stood in for. */
import { StrictMode } from 'react';
import { Provider } from 'react-redux';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';

vi.mock('@/layout/Backdrop', () => ({ default: () => null }));
vi.mock('react-router-dom', () => import('react-router'));        // one router, as the browser has
vi.mock('@/icons', () => ({ GridIcon: () => null, EyeIcon: () => null, EyeCloseIcon: () => null }));
vi.mock('@/components/common/DemoEmail', () => ({ DemoEmailButton: () => null, DemoEmailPanel: () => null }));
vi.mock('@/components/common/UnsentEmails', () => ({ UnsentEmailsButton: () => null, UnsentEmailsPanel: () => null }));
vi.mock('@/components/common/HelpMenu', () => ({ default: () => null }));
vi.mock('@/components/header/TaskManagerIndicator', () => ({ default: () => null }));
vi.mock('@/components/DataSetBadge', () => ({ DataSetBadge: () => <p>the floating badge</p> }));
vi.mock('@/pages/admin/DataBrowser', () => ({ default: () => <p>a list</p> }));
vi.mock('@/pages/Dashboard/DDCardDashboard', () => ({ default: () => <p>the dashboard</p> }));

import { store } from '@/store';
import { clearUser, setLoading, setUser } from '@/store/slices/authSlice';
import { apiClient, authClient, resetClientState } from '@/api/axios';
import { WindowManagerProvider, useWindowManager } from '@/context/WindowManagerContext';
import { AppWrapper } from '@/components/common/PageMeta';
import Router from '../Router';

const person = (id: number, role = 'admin', is_portal = false) => ({ id, email: `${id}@x.test`, name_first: `n${id}`, role, roles: [role], is_staff: !is_portal, is_portal });
const MODEL = { model: 'invoice', label: 'Invoice', app: 'transactions', example: { totals: { total: 0 } }, undefined: [], withheld: 0, columns: [{ name: 'status', type: 'CharField', description: '' }],
  schema: { totals: { type: 'object', properties: { total: { type: 'number' } } } } };
const asked: string[] = [];
const server = async (config: any) => {
  const url = String(config.url);
  asked.push(url);
  const data = url.includes('_model_list') ? { model_names: ['invoice'] }
    : url.includes('_model_json') ? (config.params?.model ? MODEL : { models: [MODEL] }) : { results: [] };
  return { status: 200, statusText: '', data: { data }, headers: {}, config };
};
apiClient.defaults.adapter = server;
authClient.defaults.adapter = server;

let manager: ReturnType<typeof useWindowManager>;
const Manager = () => { manager = useWindowManager(); return null; };
const App = () => <StrictMode><AppWrapper><Provider store={store}><WindowManagerProvider><Manager /><Router /></WindowManagerProvider></Provider></AppWrapper></StrictMode>;
const at = (path: string) => window.history.replaceState(null, '', path);
const signedIn = (who: ReturnType<typeof person>) => act(() => { store.dispatch(setUser(who as never)); store.dispatch(setLoading(false)); });
const signedOut = () => act(() => { store.dispatch(clearUser()); store.dispatch(setLoading(false)); });
const editor = () => screen.findByPlaceholderText(/Paste JSON here/) as Promise<HTMLTextAreaElement>;
const titleBar = () => document.querySelector('[data-wc="mac-top-bar"]');

beforeEach(() => { act(() => { store.dispatch(clearUser()); store.dispatch(setLoading(true)); }); asked.length = 0; });
afterEach(cleanup);

it('staff get it under the title bar, with the side menu, one tab, and the floating buttons', async () => {
  signedIn(person(5)); at('/json-tree');
  render(<App />);
  await editor();
  expect(titleBar()).not.toBeNull();
  expect(document.querySelector('[data-zone^="NavBar"]')).not.toBeNull();
  expect(manager.windows.map((w) => [w.path, w.title])).toEqual([['/json-tree', 'JSON']]);
  expect(screen.getByText('the floating badge')).toBeTruthy();
});

it('JSON in the side menu opens it as a tab; the text survives another tab; the x closes it', async () => {
  signedIn(person(5)); at('/dashboard');
  render(<App />);
  await screen.findByText('the dashboard');
  const menu = () => [...document.querySelectorAll('.sidebar-item')].find((b) => b.textContent === 'JSON')!;
  fireEvent.click(menu());
  fireEvent.change(await editor(), { target: { value: '{"mine": 1}' } });
  expect(window.location.pathname).toBe('/json-tree');
  act(() => manager.activateWindow('/dashboard'));
  expect(manager.activePath).toBe('/dashboard');
  fireEvent.click(menu());
  expect(manager.activePath).toBe('/json-tree');
  expect((await editor()).value).toBe('{"mine": 1}');
  expect(manager.windows).toHaveLength(2);
  fireEvent.click(screen.getByTitle('/json-tree').parentElement!.querySelector('[title="Close"]')!);
  expect(manager.windows.map((w) => w.path)).toEqual(['/dashboard']);
});

it('JSON handed over in the address leaves the tab at its own address', async () => {
  signedIn(person(5)); at('/json-tree?json=%7B%22sent%22%3A1%7D');
  render(<App />);
  await waitFor(async () => expect((await editor()).value).toContain('sent'));
  expect(manager.windows.map((w) => w.path)).toEqual(['/json-tree']);
});

it.each(['/json-tree', '/json-tree/'])('a visitor gets %s alone, is not sent to login, and asks the server nothing', async (path) => {
  signedOut(); at(path);
  render(<App />);
  await editor();
  expect(titleBar()).toBeNull();
  expect(screen.queryByText('the floating badge')).toBeNull();
  expect(screen.queryByText(/^Model/)).toBeNull();
  expect(window.location.pathname).toBe(path);
  expect(asked).toEqual([]);
});

it('a customer login gets it alone, with no model list', async () => {
  signedIn(person(8, 'customer', true)); at('/json-tree');
  render(<App />);
  await editor();
  expect(titleBar()).toBeNull();
  expect(screen.queryByText(/^Model/)).toBeNull();
});

it('while the session is restored neither the public page nor the login shows, then the tab', async () => {
  at('/json-tree');
  render(<App />);
  await act(async () => { await new Promise((r) => setTimeout(r, 30)); });
  expect(screen.queryByPlaceholderText(/Paste JSON here/)).toBeNull();
  expect(window.location.pathname).toBe('/json-tree');
  signedIn(person(5));
  await editor();
  expect(titleBar()).not.toBeNull();
});

it.each([['staff', person(5)], ['a customer', person(8, 'customer', true)]])('what %s typed is gone once the session ends', async (_who, who) => {
  signedIn(who); at('/json-tree');
  render(<App />);
  fireEvent.change(await editor(), { target: { value: '{"private": 1}' } });
  act(() => resetClientState());
  expect((await editor()).value).not.toContain('private');
  expect(titleBar()).toBeNull();
});

it('/json-schema: a visitor is told it is for staff and asks nothing; staff get every model', async () => {
  signedOut(); at('/json-schema');
  render(<App />);
  expect(await screen.findByText(/for company staff/)).toBeTruthy();
  expect(asked).toEqual([]);
  signedIn(person(5));
  expect(await screen.findByText('Invoice')).toBeTruthy();
  expect(screen.getByTitle('Click to copy: totals.total')).toBeTruthy();
  expect(asked.filter((u) => u.includes('_model_json'))).toHaveLength(1);
});
