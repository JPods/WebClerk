/** Unsaved edits on a record's own page are not lost by leaving it. A click in the sidebar, or on another tab and back,
 *  dropped them, and so did the x of the tab, without a word (live test 2027-01-01). Behind another window the page keeps
 *  them; closed, it sets them aside and the toast offers Undo, as its own Close does (hooks/closedDrafts). */
import { StrictMode } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

const api = vi.hoisted(() => ({ getRecord: vi.fn(), getRecords: vi.fn(), saveRecord: vi.fn(), getModelNames: vi.fn() }));
const dispatch = vi.hoisted(() => vi.fn());
const state = vi.hoisted(() => ({ auth: { isLoading: false, isAuthenticated: true, user: { id: 1, role: 'admin', roles: ['admin'], config: { ui: { detail: { auto_edit: true } } } } }, company: {}, loading: { isApiLoading: false } }));
vi.mock('@/api/wcapi', async (real) => ({ ...(await real() as object), ...api }));
vi.mock('react-redux', async (real) => ({ ...(await real() as object), useDispatch: () => dispatch, useSelector: (f: any) => f(state) }));
vi.mock('@/store/hooks', () => ({ useAppSelector: (f: any) => f(state), useAppDispatch: () => dispatch }));
vi.mock('@/context/SidebarContext', () => ({ SidebarProvider: ({ children }: any) => <>{children}</>,
  useSidebar: () => ({ isExpanded: true, isHovered: false, isMobileOpen: false, isVisible: true, toggleVisibility: () => undefined }) }));
vi.mock('@/layout/AppSidebar', () => ({ default: () => null }));
vi.mock('react-router-dom', () => import('react-router'));        // one router, as the browser has
vi.mock('@/icons', () => ({ GridIcon: () => null }));
vi.mock('@/components/common/DemoEmail', () => ({ DemoEmailButton: () => null }));
vi.mock('@/components/common/UnsentEmails', () => ({ UnsentEmailsButton: () => null }));
vi.mock('@/layout/Backdrop', () => ({ default: () => null }));
vi.mock('@/components/common/ZoneTooltip', () => ({ default: () => null }));
vi.mock('@/components/common/HelpMenu', () => ({ default: () => null }));
vi.mock('@/components/header/TaskManagerIndicator', () => ({ default: () => null }));
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({ hasModelAccess: () => true, canViewField: () => true, canEditField: () => true, getModelPermissions: () => null }) }));
const hold = vi.hoisted(() => vi.fn<(...asked: any[]) => any>(() => ({ heldBy: null, touch: () => {}, forget: () => {} })));
vi.mock('@/hooks/useEditHold', () => ({ useEditHold: hold }));
vi.mock('@/hooks/useModelBehaviors', () => ({ useModelBehaviors: () => ({}) }));
const LAYOUT = vi.hoisted(() => ({ layout: { model: 'rep', family: 'org', sections: [{ type: 'header', columns: [] }, { type: 'json_tree' }], edit_rules: {} }, loading: false, error: null, invalidate: () => {} }));
vi.mock('@/hooks/useDetailLayout', () => ({ useDetailLayout: () => LAYOUT }));
vi.mock('@/apps/transactions/components/detail/HeaderRenderer', () => ({ default: ({ onChange, data }: any) => <input aria-label={`name of ${data.id}`} value={data.name} onChange={(e) => onChange('name', e.target.value)} /> }));
vi.mock('@/apps/transactions/components/detail/JsonSectionRenderer', () => ({ default: () => null }));
vi.mock('@/components/common/DetailToolbar', () => ({ default: () => null, DetailToolbar: () => null }));
vi.mock('@/pages/admin/DataBrowser', () => ({ default: () => <p>a list</p> }));

import PrivateRoute from '../PrivateRoute';
import { runToastAction } from '@/utils/toastActions';
import { saveBody } from '@/hooks/useRecordForm';
import { WindowManagerNavigationSync, WindowManagerProvider, useWindowManager } from '@/context/WindowManagerContext';

let manager: ReturnType<typeof useWindowManager>;
const Manager = () => { manager = useWindowManager(); return null; };
const sidebar = (path: string) => act(() => { manager.ensureWindow(path, path); manager.activateWindow(path); });   // as AppSidebar does
const field = async (id = 7) => (await screen.findAllByLabelText(`name of ${id}`))[0] as HTMLInputElement;   // the form draws two header cards
const start = async (path = '/action/7') => {
  render(<StrictMode><WindowManagerProvider><MemoryRouter initialEntries={[path]}><WindowManagerNavigationSync /><Manager />
    <Routes><Route element={<PrivateRoute />}><Route path="/:model" element={null} /><Route path="/:model/:id" element={null} /></Route></Routes>
  </MemoryRouter></WindowManagerProvider></StrictMode>);
  await field();
};
beforeEach(() => {
  dispatch.mockReset(); hold.mockClear();
  api.getRecords.mockReset().mockResolvedValue({ results: [] });
  api.getRecord.mockReset().mockImplementation(async (_m: string, id: number) => ({ record: { id: Number(id), version: 1, name: 'stored' }, may_edit: true }));
});
afterEach(cleanup);

const typeInto = async (text: string) => { fireEvent.change(await field(), { target: { value: text } }); await waitFor(async () => expect((await field()).value).toBe(text)); };
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 30)); });
const close = (path: string) => fireEvent.click(screen.getByTitle(path).parentElement!.querySelector('[title="Close"]')!);
const toast = () => dispatch.mock.calls.map(([a]) => a?.payload).filter((p) => p?.action).slice(-1)[0];
const holding = () => hold.mock.calls.slice(-1)[0][2];          // whether the form on screen asks for the record's hold

it('behind another window the page keeps its edits, and its hold; back in front they are there', async () => {
  await start();
  await typeInto('typed');
  sidebar('/order');
  await screen.findByText('a list');
  await settle();
  expect(holding()).toBe(true);
  fireEvent.click(screen.getByTitle('/action/7'));
  await waitFor(() => expect(manager.activePath).toBe('/action/7'));
  await settle();
  expect((await field()).value).toBe('typed');
});

it('with nothing unsaved the hold is given back on going to another window', async () => {
  await start();
  sidebar('/order');
  await settle();
  expect(holding()).toBe(false);
});

it('the x of its tab sets the edits aside, and Undo opens the record with them', async () => {
  await start();
  await typeInto('typed');
  close('/action/7');
  await waitFor(() => expect(screen.queryAllByLabelText('name of 7')).toEqual([]));
  expect(toast()).toMatchObject({ message: 'Edits to action #7 were not saved', action: { label: 'Undo' } });
  act(() => runToastAction(toast().action.id));
  await waitFor(async () => expect((await field()).value).toBe('typed'));
});

// Cancelled edits came back the next time the record's page opened, Undo pressed or not (live test 2027-01-01).
it('without Undo the edits are gone: the page opened again shows the record as stored', async () => {
  await start();
  await typeInto('typed');
  close('/action/7');
  await settle();
  sidebar('/action/7');
  await settle();
  expect((await field()).value).toBe('stored');
});

it('Undo after the page was opened again puts the edits on that page, and only once', async () => {
  await start();
  await typeInto('typed');
  close('/action/7');
  await settle();
  sidebar('/action/7');
  await settle();
  const undo = toast().action.id;
  act(() => runToastAction(undo));
  await waitFor(async () => expect((await field()).value).toBe('typed'));
  close('/action/7');
  await settle();
  sidebar('/action/7');
  await settle();
  expect((await field()).value).toBe('stored');
});

it('the x of a tab with nothing unsaved says nothing', async () => {
  await start();
  close('/action/7');
  await settle();
  expect(toast()).toBeUndefined();
});

// An order closed by the x after coming back to it by its tab left the page in front dead: its content was inert and no
// tab was marked active (live test 2027-01-01). Whatever is opened, switched and closed, the window drawn on top is the
// active one, it takes clicks and keys, and every other is inert.
const drawn = () => [...document.querySelectorAll<HTMLElement>('[data-wc="mac-window-chrome"]')]
  .sort((a, b) => Number(a.style.zIndex) - Number(b.style.zIndex)).map((w) => w.firstElementChild!.hasAttribute('inert'));
const tab = (path: string) => fireEvent.click(screen.getByTitle(path));
const link = (path: string) => act(() => manager.ensureWindow(path, path));   // as a panel's row, or Undo
const steps: Record<string, (path: string) => void> = { sidebar, tab, close, link };
it.each([
  ['the report: sidebar, back by the tab, x', 'sidebar /invoice, tab /action/7, close /action/7'],
  ['three windows, back by the tab, x', 'link /action/8, sidebar /invoice, tab /action/7, close /action/7'],
  ['the first closed from behind', 'sidebar /invoice, close /action/7'],
  ['back and forth, then both orders of closing', 'sidebar /invoice, tab /action/7, tab /invoice, tab /action/7, close /invoice'],
  ['each closed in turn', 'sidebar /invoice, link /action/8, tab /action/7, close /action/7, close /action/8'],
  ['a link to a window already open behind', 'sidebar /invoice, link /action/7'],
  ['opened again after closing', 'sidebar /invoice, tab /action/7, close /action/7, link /action/7, close /invoice'],
])('the window in front is never inert: %s', async (_name, sequence) => {
  await start();
  for (const step of sequence.split(', ')) {
    const [what, path] = step.split(' ');
    await act(async () => { steps[what](path); });
    await settle();
    const inert = drawn();
    expect([step, ...inert]).toEqual([step, ...inert.map((_, i) => i < inert.length - 1)]);
    expect(manager.windows.map((w) => w.path)).toContain(manager.activePath);
  }
});

it('edits put back after someone else saved the record go with the version they were made on', () => {
  const now = { id: 7, version: 2, name: 'theirs' };
  const mine = { id: 7, version: 1, name: 'typed' };
  expect(saveBody('action', now, mine).sent).toEqual({ id: 7, version: 1, name: 'typed' });          // the server refuses it (412)
  expect(saveBody('action', now, { ...now, name: 'typed' }).sent).toEqual({ id: 7, version: 2, name: 'typed' });
});
