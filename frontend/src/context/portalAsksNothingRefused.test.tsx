/** The app's own frame asks for nothing a portal login is refused (D3): the staff list was refused 400 and the
 *  agents' messages 403 on every portal page. A staff login still gets both. */
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

const { auth, get, getRecord, getRecords, manageAction } = vi.hoisted(() => ({
  auth: { user: null as any, isAuthenticated: false }, get: vi.fn(), getRecord: vi.fn(), getRecords: vi.fn(), manageAction: vi.fn() }));
vi.mock('@/api/axios', () => ({ default: { get } }));
vi.mock('@/store/hooks', () => ({ useAppSelector: (pick: any) => pick({ auth }) }));
vi.mock('@/api/wcapi', () => ({ getRecord, getRecords, manageAction }));
import { AliceProvider, useAlice } from './AliceContext';
import { PermissionsProvider, useMayView, usePermissions } from './PermissionsContext';
import { StaffBadgePrefsProvider, useStaffBadgePrefs } from './StaffBadgePrefsContext';

/** What /wcapi/_permissions/ says of the contact model, by role. */
const VIEWS = { sales: ['id', 'attention', 'is_staff', 'config'], rep: ['id', 'attention', 'is_staff', 'config'], customer: ['id', 'attention'] };
const signIn = (role: keyof typeof VIEWS) => {
  auth.user = { id: 7, role, roles: [role], is_portal: role === 'customer' };      // as the sign-in answers (authSlice)
  auth.isAuthenticated = true;
  get.mockResolvedValue({ data: { data: { user_id: 7, roles: [role], is_superuser: false, models: {
    contact: { view: true, view_fields: VIEWS[role], edit: false, create: false, delete: false } } } } });
};
const Said = () => {
  const { loading } = usePermissions();
  const { lastRefresh } = useAlice();
  return <p>{loading ? 'loading' : 'ready'} {useStaffBadgePrefs().getBadgePrefs(3)?.bg_color ?? 'plain'} {lastRefresh ? 'hints read' : 'no hints'}</p>;
};
const page = () => render(<AliceProvider><PermissionsProvider><StaffBadgePrefsProvider><Said /></StaffBadgePrefsProvider></PermissionsProvider></AliceProvider>);

beforeEach(() => {
  auth.user = null; auth.isAuthenticated = false;
  for (const f of [get, getRecord, getRecords, manageAction]) f.mockReset();
  getRecord.mockResolvedValue({ metadata: {} });
  getRecords.mockImplementation(async (model: string) => (model === 'contact' ? [{ id: 3, config: { ui: { badge: { bg_color: '#123456' } } } }] : { results: [] }));
  manageAction.mockResolvedValue({ messages: [] });
});
afterEach(cleanup);

it('a portal login is asked for no staff list and no agent messages', async () => {
  signIn('customer');
  page();
  expect(await screen.findByText('ready plain no hints')).toBeTruthy();
  expect(getRecords).not.toHaveBeenCalled();
  expect(manageAction).not.toHaveBeenCalled();
});

it('a staff login still has its colleagues\' badges and the agents\' messages', async () => {
  signIn('sales');
  page();
  expect(await screen.findByText('ready #123456 hints read')).toBeTruthy();
  expect(getRecords).toHaveBeenCalledWith('contact', { is_staff: true, limit: 500 });
  await waitFor(() => expect(manageAction).toHaveBeenCalledWith('check_agent_inbox', { agent: 'alice', unread_only: true }));
});

it('a rep has the hints and is not asked for the agents\' messages, which the server keeps for employees (browser pass m21, defect 17)', async () => {
  signIn('rep');
  page();
  expect(await screen.findByText('ready #123456 hints read')).toBeTruthy();
  expect(manageAction).not.toHaveBeenCalledWith('check_agent_inbox', expect.anything());
});

it('nobody signed in is not asked about', async () => {
  page();
  expect(await screen.findByText('ready plain no hints')).toBeTruthy();
  expect(getRecords).not.toHaveBeenCalled();
});

// A rep reads the projects that list them (Bill, Q893, 2026-12-30), so the server's answer says a rep views projects
// and a page that waits on it (the action list's newest open project, useDataBrowser) asks again. Terms stay unasked.
it('a page asks for projects when the answer says the login views them, and not for a model it says is not viewed', async () => {
  auth.user = { id: 7, role: 'rep', roles: ['rep'], is_portal: false };
  auth.isAuthenticated = true;
  get.mockResolvedValue({ data: { data: { user_id: 7, roles: ['rep'], is_superuser: false, models: {
    project: { view: true, edit: false, create: false, delete: false },
    term: { view: false, edit: false, create: false, delete: false } } } } });
  const Asks = () => {
    const { mayView, loading } = useMayView();
    return <p>{loading ? 'loading' : `project ${mayView('project')} term ${mayView('term')}`}</p>;
  };
  render(<PermissionsProvider><Asks /></PermissionsProvider>);
  expect(await screen.findByText('project true term false')).toBeTruthy();
});
