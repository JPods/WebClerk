/** The portal console of a vendor and of a manufacturer links to Kanban and Gantt, where the projects and Actions
 *  that list them are shown (Bill, 2026-12-30; browser walk 2026-12-31, defect 34: there was no way to either). A
 *  customer's console has no such links: those two pages are not opened to it. */
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

let role = 'vendor';
vi.mock('../../../api/wcapi', () => ({ getRecords: () => Promise.resolve({ results: [], total: 0 }), refusedFrom: (e: any) => ({ message: String(e) }) }));
vi.mock('../../../api/auth', () => ({ logout: vi.fn() }));
vi.mock('../../../store/hooks', () => ({ useAppSelector: (f: any) => f({ auth: { user: { id: 5, is_portal: true, role, roles: [role] } } }) }));
vi.mock('../../../components/common/DemoEmail', () => ({ DemoEmailButton: () => null }));
vi.mock('@/components/common/ValueLabel', () => ({ default: (p: any) => <>{p.value}</> }));
vi.mock('../../Portal/CustomerConsole', () => ({ default: () => <div>customer console</div> }));
vi.mock('../../Portal/AssigneeConsole', () => ({ default: () => <div>assignee console</div> }));

import PortalDashboard from '../PortalDashboard';

const links = () => screen.queryAllByRole('link').map((a) => [a.textContent, a.getAttribute('href')]);
const shown = (as: string) => { role = as; return render(<MemoryRouter><PortalDashboard /></MemoryRouter>); };

describe('the portal console', () => {
  it.each(['vendor', 'manufacturer'])("a %s's links to Kanban and Gantt", async (as) => {
    shown(as);
    expect(await screen.findByText('The projects and Actions that list you:')).toBeTruthy();
    expect(links()).toEqual([['Kanban', '/kanban'], ['Gantt', '/gantt']]);
  });

  it.each(['customer', 'buyer', 'assignee'])("a %s's has neither", async (as) => {
    shown(as);
    expect(await screen.findByText(/console$/)).toBeTruthy();
    expect(links()).toEqual([]);
    expect(screen.queryByText('The projects and Actions that list you:')).toBeNull();
  });
});
