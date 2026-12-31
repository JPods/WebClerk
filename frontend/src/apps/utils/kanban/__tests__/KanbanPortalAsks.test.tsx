/**
 * The Kanban board of a vendor or a manufacturer asks for nothing its role is refused. The list of the company's
 * staff ("the people to assign") is refused to a portal login (400 field_not_viewable: is_staff, is_active), and it
 * assigns nobody, so its board does not ask (browser walk 2026-12-31, defect 34). Staff and a rep ask as before.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';

let user: any = null;
const asked: Array<[string, any]> = [];
vi.mock('@/api/wcapi', () => ({
  getRecords: (model: string, params: any) => { asked.push([model, params]); return Promise.resolve({ results: [], total: 0 }); },
  manageAction: vi.fn(), saveRecord: vi.fn(), refusedFrom: (e: any) => ({ message: String(e) }),
}));
vi.mock('@/store/hooks', () => ({ useAppSelector: (f: any) => f({ auth: { user } }) }));
vi.mock('@/services/madeIn', () => ({ makeIn: vi.fn() }));
vi.mock('../../../core/models/action/pages/ActionFloatingWindow', () => ({ ActionFloatingWindow: () => null }));
vi.mock('../ProjectContactManager', () => ({ ProjectContactManager: () => null }));

import KanbanBoardPage from '../KanbanBoardPage';

const staffAsked = () => asked.filter(([model, params]) => model === 'contact' && params?.is_staff);
const settled = () => waitFor(() => expect(asked.some(([model, params]) => model === 'project' && params?.fields === 'prefs')).toBe(true));

beforeEach(() => { asked.length = 0; });

describe('what the Kanban board asks as it loads', () => {
  it.each(['vendor', 'manufacturer'])('a %s login is not asked for the staff list, and still gets its projects and cards', async (role) => {
    user = { id: 9, is_portal: true, role, roles: [role] };
    render(<MemoryRouter><KanbanBoardPage /></MemoryRouter>);
    await settled();
    expect(staffAsked()).toEqual([]);
    expect(asked.map(([model]) => model).sort()).toEqual(['action', 'project', 'project']);
  });

  it.each(['sales', 'rep'])('a %s login asks for it as before', async (role) => {
    user = { id: 3, is_portal: false, role, roles: [role] };
    render(<MemoryRouter><KanbanBoardPage /></MemoryRouter>);
    await settled();
    expect(staffAsked()).toEqual([['contact', { is_staff: true, is_active: true, limit: 200 }]]);
  });
});
