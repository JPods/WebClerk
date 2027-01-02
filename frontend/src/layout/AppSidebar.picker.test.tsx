/** Cmd+click on Models or Dashboards in the side menu chooses what is listed there (Bill, 2027-01-02). */
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';

const h = vi.hoisted(() => ({ setUI: vi.fn() }));
vi.mock('@/api/wcapi', async (real) => ({ ...(await real<object>()), getModelNames: vi.fn(async () => ({ model_names: [] })) }));
vi.mock('@/utils/contactUI', async (real) => ({ ...(await real<object>()), setUI: h.setUI }));
vi.mock('../context/WindowManagerContext', () => ({ useWindowManager: () => ({ windows: [], ensureWindow: vi.fn(), activateWindow: vi.fn(), activePath: '/' }) }));
vi.mock('../context/SidebarContext', () => ({
  useSidebar: () => ({ isExpanded: true, isMobileOpen: false, isHovered: false, isVisible: true, setIsHovered: vi.fn(), toggleVisibility: vi.fn() }),
}));
vi.mock('../store/hooks', () => ({ useAppSelector: (pick: (s: unknown) => unknown) => pick({ auth: { user: { id: 2, role: 'sales' } } }) }));
vi.mock('react-redux', async (real) => ({ ...(await real<object>()), useDispatch: () => vi.fn() }));
import AppSidebar from './AppSidebar';

beforeEach(() => { localStorage.clear(); h.setUI.mockClear(); });
afterEach(cleanup);

it.each([['Models', { metaKey: true }], ['Models', { ctrlKey: true }], ['Dashboards', { metaKey: true }], ['Dashboards', { metaKey: true, altKey: true }]])(
  'opens the picker for %s with %o, and the same click closes it', async (section, keys) => {
    render(<AppSidebar />);
    fireEvent.click(screen.getByText(section));
    expect(screen.queryByText('Save')).toBeNull();          // a plain click does nothing
    fireEvent.click(screen.getByText(section), keys);
    expect(await screen.findByText('Save')).toBeTruthy();
    fireEvent.click(screen.getByText(section), keys);
    expect(screen.queryByText('Save')).toBeNull();
  });

it('saves a dashboard taken off the list', async () => {
  render(<AppSidebar />);
  fireEvent.click(screen.getByText('Dashboards'), { metaKey: true });
  await screen.findByText('Save');
  fireEvent.click(screen.getAllByText('Kanban')[0]);
  fireEvent.click(screen.getByText('Save'));
  const saved = h.setUI.mock.calls.find(([key]) => key === 'navbar.dashboards')![1];
  expect(saved).not.toContain('kanban');
  expect(saved).toContain('gantt');
});
