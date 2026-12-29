/** The comment channels drawn, and those a person may write, are the server's for their role (S2-014):
 *  the screen kept its own role list, in which sales, accounting and the rest did not exist. */
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';

const { may } = vi.hoisted(() => ({ may: { view: [] as string[], edit: [] as string[] } }));
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({
  canViewField: (_m: string, f: string) => may.view.some((v) => f.startsWith(v)),
  canEditField: (_m: string, f: string) => may.edit.some((v) => f.startsWith(v)),
}) }));
vi.mock('@/store/hooks', () => ({ useAppSelector: (pick: any) => pick({ auth: { user: { id: 7, role: 'sales', email: 'sam@example.com' } } }) }));
import CommentsPanel from './CommentsPanel';

const said = (mgs: string) => [{ user: 'Pat', mgs, time: 'now' }];
const panel = (onSave?: any) => render(<CommentsPanel entityType="order" entityId={3} isEditing onChange={() => {}} onSave={onSave}
  comments={{ process: said('from process'), public: said('from public') }} />);

beforeEach(() => { may.view = []; may.edit = []; });
afterEach(cleanup);

it('a role that reads one channel is shown that one', () => {
  may.view = ['comments.public'];
  const { container } = panel();
  expect(container.innerHTML).toContain('from public');
  expect(container.innerHTML).not.toContain('from process');
  expect(screen.queryByText('partner')).toBeNull();
});

it('a role that reads none has no panel', () => {
  const { container } = panel();
  expect(container.innerHTML).not.toMatch(/from p|partner|Comments</);
});

it('a role that edits one channel writes in that one only', () => {
  may.view = ['comments.public', 'comments.process'];
  may.edit = ['comments.public'];
  const { container } = panel();
  expect(container.querySelectorAll('textarea, input').length).toBe(1);
});

it('a person with no name is their role in public, which the customer reads, and their address only inside', () => {
  may.view = may.edit = ['comments.public', 'comments.process'];
  const onSave = vi.fn(async () => {});
  panel(onSave);
  fireEvent.click(screen.getByTitle('Add public comment'));
  fireEvent.click(screen.getByTitle('Add process comment'));
  const [[inPublic], [inProcess]] = onSave.mock.calls as any;
  expect(inPublic.public[1].user).toBe('sales');
  expect(inProcess.process[1].user).toBe('sam@example.com');
});
