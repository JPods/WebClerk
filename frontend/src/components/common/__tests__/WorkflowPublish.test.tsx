// @vitest-environment jsdom
// Workflow, Publish on an item (item~publish; the lead's decision, 2026-12-30): offered to production, an admin and a
// superuser on an item that is unpublished (security_level 0), and to nobody on one that is published.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { Provider } from 'react-redux';
import { configureStore } from '@reduxjs/toolkit';
import { MemoryRouter } from 'react-router-dom';

const { post } = vi.hoisted(() => ({ post: vi.fn() }));
vi.mock('@/api/axios', () => ({ default: { post }, authClient: {} }));
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({ hasModelAccess: () => true }) }));

import WorkflowSelect, { publishDone } from '../WorkflowSelect';

const offered = (user: Record<string, unknown>, security_level: number) => {
  const store = configureStore({ reducer: { auth: () => ({ user }), toast: (s: unknown[] = [], a: any) => (a.type?.includes('showToast') ? [...s, a.payload] : s) } });
  render(<MemoryRouter><Provider store={store}>
    <WorkflowSelect modelName="item" record={{ id: 7, security_level }} /></Provider></MemoryRouter>);
  return screen.queryAllByRole('option').map((o) => (o as HTMLOptionElement).value).filter(Boolean);
};
afterEach(cleanup);

describe('Workflow, Publish on an item', () => {
  it.each([[{ role: 'production' }], [{ role: 'admin' }], [{ role: 'sales', is_superuser: true }]])(
    'is offered to %o on an unpublished item', (user) => {
      expect(offered(user, 0)).toContain('publish');
    });
  it.each(['accounting', 'sales', 'warehouse', 'support', 'agent', 'rep'])('is not offered to %s', (role) => {
    expect(offered({ role }, 0)).not.toContain('publish');
  });
  it('is not offered on an item that is published', () => {
    expect(offered({ role: 'admin' }, 1)).not.toContain('publish');
    cleanup();
    expect(offered({ role: 'production' }, 4)).not.toContain('publish');
  });
  it('posts the command on the record after the person confirms', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    post.mockResolvedValue({ data: { data: { result: { id: 7, published: true, already_published: false, messages: [] } } } });
    offered({ role: 'production' }, 0);
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'publish' } });
    await waitFor(() => expect(post).toHaveBeenCalledWith('/wcapi/item/7/publish/', {}));
  });
  it('says an item published already as that', () => {
    expect(publishDone({ published: true })).toBe('Published');
    expect(publishDone({ published: false, already_published: true })).toBe('Already published');
  });
});
