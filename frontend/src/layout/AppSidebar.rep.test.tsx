/** A rep's side menu is not the staff menu (browser pass m21, defect 17): Administration, databrowser and JSON were
 *  listed for a rep who had saved no menu. The real utils/contactUI is used: an empty browser, so the default. */
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';

const { auth } = vi.hoisted(() => ({ auth: { user: { id: 1, role: 'rep' } as Record<string, unknown> } }));
vi.mock('@/api/wcapi', async (real) => ({ ...(await real<object>()), getModelNames: vi.fn(async () => ({ model_names: [] })) }));
vi.mock('../context/WindowManagerContext', () => ({ useWindowManager: () => ({ windows: [], ensureWindow: vi.fn(), activateWindow: vi.fn(), activePath: '/' }) }));
vi.mock('../context/SidebarContext', () => ({
  useSidebar: () => ({ isExpanded: true, isMobileOpen: false, isHovered: false, isVisible: true, setIsHovered: vi.fn(), toggleVisibility: vi.fn() }),
}));
vi.mock('../store/hooks', () => ({ useAppSelector: (pick: (s: unknown) => unknown) => pick({ auth }) }));
vi.mock('react-redux', async (real) => ({ ...(await real<object>()), useDispatch: () => vi.fn() }));

import AppSidebar from './AppSidebar';

const REP_MENU = ['Dashboard', 'Products', 'Transactions', 'Orgs', 'Kanban', 'Gantt'];
const STAFF_ONLY = ['Administration', 'databrowser', 'JSON', 'Inventory Adjustment', 'My Week'];
beforeEach(() => { localStorage.clear(); });
afterEach(cleanup);

it('a rep is shown the pages a rep uses, and none of the company\'s own', () => {
  auth.user = { id: 1, role: 'rep' };
  render(<AppSidebar />);
  // The owner's list (Bill, 2026-12-30, Q888, revised the same day: "keep Kanban and Gantt also").
  for (const name of REP_MENU) expect(screen.getByText(name)).toBeTruthy();
  for (const name of STAFF_ONLY) expect(screen.queryByText(name)).toBeNull();
  // exactly those six dashboards, in that order
  const shown = screen.getAllByRole('button').map((b) => b.textContent?.trim()).filter((n) => REP_MENU.includes(n || ''));
  expect(shown).toEqual(REP_MENU);
});

it('an employee is still shown them', () => {
  auth.user = { id: 2, role: 'sales' };
  render(<AppSidebar />);
  for (const name of [...STAFF_ONLY, 'Kanban', 'Gantt']) expect(screen.getByText(name)).toBeTruthy();
});
