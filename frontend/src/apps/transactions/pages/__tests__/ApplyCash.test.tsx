// @vitest-environment jsdom
// Applying cash across invoices is accounting's and admin's, as the server holds it (Bill, 2026-12-28, Q822).
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';

const { everyRecord, who } = vi.hoisted(() => ({ everyRecord: vi.fn().mockResolvedValue([]), who: { role: '' } }));
vi.mock('@/api/everyRecord', () => ({ everyRecord }));
vi.mock('@/api/axios', () => ({ default: {}, authClient: {} }));
vi.mock('react-redux', () => ({ useDispatch: () => vi.fn() }));
vi.mock('@/store/hooks', () => ({ useAppSelector: (f: any) => f({ auth: { user: { role: who.role } } }) }));
vi.mock('@/components/common/PageBreadCrumb', () => ({ default: () => null }));

import ApplyCash from '../ApplyCash';

afterEach(() => { cleanup(); everyRecord.mockClear(); });

describe('Apply Cash', () => {
  it.each(['production', 'warehouse', 'support', 'sales'])('says to %s who applies it, and reads nothing', (role) => {
    who.role = role;
    render(<ApplyCash />);
    expect(screen.getByText(/applied here by accounting and admin/)).toBeTruthy();
    expect(everyRecord).not.toHaveBeenCalled();
  });
  it.each(['accounting', 'admin'])('opens for %s', (role) => {
    who.role = role;
    render(<ApplyCash />);
    expect(screen.queryByText(/applied here by accounting and admin/)).toBeNull();
    expect(everyRecord).toHaveBeenCalled();
  });
});
