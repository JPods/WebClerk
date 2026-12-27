// @vitest-environment jsdom
// Admin Tools and Select Lists open for an admin and a superuser (Bill, Q731), and Admin Tools
// shows each the tools assigned to them.
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { Provider } from 'react-redux';
import { configureStore } from '@reduxjs/toolkit';

const tool = (ida: string, role_required: string | null) => ({ id: ida.length, ida, name: ida, config: { command: ida }, role_required });
vi.mock('@/api/wcapi', async (original) => ({
  ...(await original<typeof import('@/api/wcapi')>()),
  getRecords: async (model: string) => ({ results: model === 'report'
    ? [tool('for-admin', 'admin'), tool('for-superuser', 'superuser'), tool('for-nobody', null)] : [] }),
}));

import AdminTools from '../AdminTools';
import SelectListEditor from '../SelectListEditor';

const show = (page: React.ReactElement, user: object) => render(
  <Provider store={configureStore({ reducer: { auth: () => ({ user }) } })}>{page}</Provider>);

describe('Admin Tools', () => {
  it("shows an admin the admin's tools and no other", async () => {
    show(<AdminTools />, { role: 'admin' });
    expect((await screen.findAllByText('for-admin')).length).toBeGreaterThan(0);
    expect(screen.queryByText('for-superuser')).toBeNull();
    expect(screen.queryByText('for-nobody')).toBeNull();
  });
  it('shows a superuser every tool that is assigned', async () => {
    show(<AdminTools />, { role: 'admin', is_superuser: true });
    expect((await screen.findAllByText('for-superuser')).length).toBeGreaterThan(0);
    expect(screen.queryAllByText('for-admin').length).toBeGreaterThan(0);
    expect(screen.queryByText('for-nobody')).toBeNull();
  });
  it.each(['sales', 'accounting', 'agent', 'rep'])('is closed to %s', (role) => {
    show(<AdminTools />, { role });
    expect(screen.getByText(/for an admin or a superuser/)).toBeTruthy();
  });
});

describe('Select Lists', () => {
  it('opens for an admin', () => {
    show(<SelectListEditor />, { role: 'admin' });
    expect(screen.queryByText(/access required|for an admin/i)).toBeNull();
  });
  it('is closed to sales', () => {
    show(<SelectListEditor />, { role: 'sales' });
    expect(screen.getByText(/for an admin or a superuser/)).toBeTruthy();
  });
});
