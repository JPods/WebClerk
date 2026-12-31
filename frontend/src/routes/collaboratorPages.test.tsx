/**
 * A vendor's and a manufacturer's login opens Kanban and Gantt, and nothing else of the staff app (Bill, 2026-12-30:
 * "These can display in Kanban and Gantt. We want to collaborate with outside contributors."). Before, every address
 * of the staff app sent a portal login to /portal, these two with the rest (browser walk 2026-12-31, defect 34).
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';

let user: any = null;
const asked: string[] = [];
vi.mock('../store/hooks', () => ({ useAppSelector: (f: any) => f({ auth: { isLoading: false, isAuthenticated: true, user } }) }));
vi.mock('react-redux', () => ({ useDispatch: () => (a: any) => { asked.push(String(a?.type ?? a)); } }));
vi.mock('@/store/slices/companySlice', async (original) => ({ ...(await original() as object), fetchBootstrap: () => ({ type: 'bootstrap' }) }));
vi.mock('../context/SidebarContext', () => ({
  SidebarProvider: ({ children }: any) => <>{children}</>,
  useSidebar: () => ({ isExpanded: true, isHovered: false, isMobileOpen: false, isVisible: true, toggleVisibility: () => undefined }),
}));
vi.mock('../context/WindowManagerContext', () => ({
  useWindowManager: () => ({ ensureWindow: () => undefined, windows: [], activePath: null, skipAutoCreateForPathRef: { current: null } }),
}));
vi.mock('../layout/AppSidebar', () => ({ default: () => <div>the staff side menu</div> }));
vi.mock('../layout/Backdrop', () => ({ default: () => null }));
vi.mock('../layout/MacTopBar', () => ({ default: () => <div>the staff top bar</div> }));
vi.mock('../layout/MacWindowChrome', () => ({ default: ({ children }: any) => <>{children}</> }));
vi.mock('@/components/common/ZoneTooltip', () => ({ default: () => null }));
vi.mock('../pages/NotFoundPage', () => ({ default: () => null }));
vi.mock('./protectedRoutesConfig', async () => {
  const { Navigate } = await import('react-router-dom');
  return {
    resolveWindowElement: (path: string) => (path.startsWith('/multi-project-gantt') ? <Navigate to="/gantt" replace />
      : <div>{`the page at ${path}`}</div>),
  };
});

import PrivateRoute from './PrivateRoute';
import { COLLABORATOR_PAGES, collaboratorMayOpen, isCollaborator } from './collaboratorPages';

const Where: React.FC = () => <div>{`now at ${useLocation().pathname}`}</div>;
const open = (path: string) => render(
  <MemoryRouter initialEntries={[path]}>
    <Routes>
      <Route path="/portal" element={<Where />} />
      <Route path="*" element={<><PrivateRoute /><Where /></>} />
    </Routes>
  </MemoryRouter>);

const portal = (role: string) => ({ id: 7, is_portal: true, role, roles: [role] });
/** Every address the staff app draws, with a number where a route names one. */
const STAFF_ADDRESSES = ['/', '/dashboard', '/databrowser', '/action', '/project', '/project/1', '/action/1', '/invoice',
  '/invoice/1', '/purchase', '/purchase/1', '/item', '/contact', '/admin-tools', '/alice-dashboard', '/timesheet',
  '/clock', '/packing', '/setting', '/select-lists', '/help', '/kanban-board-data', '/journalize/invoice',
  '/period-close', '/connection-console', '/held-documents', '/inventory-dashboard', '/defaults', '/profile'];

beforeEach(() => { asked.length = 0; });

describe.each(['vendor', 'manufacturer'])('a %s login', (role) => {
  beforeEach(() => { user = portal(role); });

  it.each(['/kanban', '/gantt'])('opens %s: the page alone, with the way back to its portal console', (path) => {
    open(path);
    expect(screen.getByText(`the page at ${path}`)).toBeTruthy();
    expect(screen.getByText(`now at ${path}`)).toBeTruthy();
    expect(screen.queryByText('the staff side menu')).toBeNull();
    expect(screen.queryByText('the staff top bar')).toBeNull();
    const links = screen.getAllByRole('link').map((a) => [a.textContent, a.getAttribute('href')]);
    expect(links).toEqual([['Portal', '/portal'], ['Kanban', '/kanban'], ['Gantt', '/gantt']]);
    expect(asked).toEqual(['bootstrap']);
  });

  it('keeps the project a link names (/kanban?project=4)', () => {
    open('/kanban?project=4');
    expect(screen.getByText('the page at /kanban?project=4')).toBeTruthy();
  });

  it("follows Kanban's own Multi-Project link to Gantt", () => {
    open('/multi-project-gantt');
    expect(screen.getByText('the page at /gantt')).toBeTruthy();
  });

  it.each(STAFF_ADDRESSES)('is sent to /portal from %s, as before', (path) => {
    open(path);
    expect(screen.getByText('now at /portal')).toBeTruthy();
    expect(screen.queryByText(/^the page at/)).toBeNull();
  });
});

describe('everyone else is where they were', () => {
  it.each(['customer', 'buyer', 'assignee'])('a %s login is sent to /portal from Kanban and Gantt', (role) => {
    user = portal(role);
    for (const path of ['/kanban', '/gantt']) {
      const { unmount } = open(path);
      expect(screen.getByText('now at /portal')).toBeTruthy();
      unmount();
    }
  });

  it('a staff login, and a rep, get the staff app with its menus', () => {
    for (const role of ['sales', 'rep']) {
      user = { id: 3, is_portal: false, role, roles: [role] };
      const { unmount } = open('/kanban');
      expect(screen.getByText('the staff side menu')).toBeTruthy();
      expect(screen.getByText('now at /kanban')).toBeTruthy();
      unmount();
    }
  });

  it('a vendor role on a login that is not a portal one opens nothing by this list', () => {
    expect(isCollaborator({ is_portal: false, roles: ['vendor'] })).toBe(false);
    expect(isCollaborator(null)).toBe(false);
  });
});

describe('the list itself', () => {
  it('is Kanban, Gantt and the address that only leads to Gantt', () => {
    expect(COLLABORATOR_PAGES).toEqual(['/kanban', '/gantt', '/multi-project-gantt']);
  });

  it('admits no other address the staff app draws, whatever it is', async () => {
    const vendor = portal('vendor');
    const { protectedRoutesConfig: staffPages } = await vi.importActual<typeof import('./protectedRoutesConfig')>('./protectedRoutesConfig');
    const drawn = staffPages.map((r) => r.path.replace(/:\w+\??/g, '1'));
    expect(drawn.length).toBeGreaterThan(100);
    const opened = drawn.filter((path) => collaboratorMayOpen(vendor, path));
    expect(opened.sort()).toEqual(['/gantt', '/kanban', '/multi-project-gantt']);
    expect(collaboratorMayOpen(vendor, '/kanban/')).toBe(true);
    expect(collaboratorMayOpen(vendor, '/kanbanx')).toBe(false);
    expect(collaboratorMayOpen(vendor, '/kanban/1')).toBe(false);
  });
});
