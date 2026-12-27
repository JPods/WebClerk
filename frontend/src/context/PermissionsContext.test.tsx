/** What the server says a login may read reaches the screens (Q572): the answer is read out of its
 *  envelope, read again when a person signs in, and a model the role does not view has its words. */
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';

const { get, auth } = vi.hoisted(() => ({ get: vi.fn(), auth: { user: null as any } }));
vi.mock('@/api/axios', () => ({ default: { get } }));
vi.mock('@/store/hooks', () => ({ useAppSelector: (pick: any) => pick({ auth }) }));
import { PermissionsProvider, usePermissions } from './PermissionsContext';

const rep = { user_id: 7, roles: ['rep'], org_ids: {}, contact_id: 7, is_superuser: false, models: {
  order: { view: true, view_fields: ['id', 'totals.total'], edit: true, edit_fields: ['status'], create: true, delete: false },
  cash: { view: false, edit: false, create: false, delete: false },
  document: { view: true, edit: false, create: false, delete: false, purposes: ['checklist'] } } };
const Said = () => {
  const p = usePermissions();
  return <p>{p.loading ? 'loading' : JSON.stringify([p.canViewField('order', 'totals.total'), p.canViewField('order', 'totals.cost'),
    p.viewRefusal('order'), p.viewRefusal('cash'), p.viewRefusal('not_a_model')])}</p>;
};
const Limits = () => { const p = usePermissions(); return <p>{JSON.stringify([p.viewLimit('document'), p.viewLimit('order')])}</p>; };
const page = () => <PermissionsProvider><Said /></PermissionsProvider>;

beforeEach(() => { get.mockReset().mockResolvedValue({ data: { status: 'success', data: rep } }); auth.user = null; });
afterEach(cleanup);

it('nobody signed in is not asked about', () => {
  render(page());
  expect(get).not.toHaveBeenCalled();
  expect(screen.getByText('[false,false,null,null,null]')).toBeTruthy();
});

it('what the server answers at sign-in is what the screens are told', async () => {
  const { rerender } = render(page());
  auth.user = { id: 7 };
  rerender(page());
  expect(await screen.findByText('[true,false,null,"Your role does not view cash records.",null]')).toBeTruthy();
  expect(get).toHaveBeenCalledTimes(1);
});

it('a model the role reads in part has its words for an empty list', async () => {
  auth.user = { id: 7 };
  render(<PermissionsProvider><Limits /></PermissionsProvider>);
  expect(await screen.findByText(
    '["Your role sees only checklist document records, and none is here. There may be others.",null]')).toBeTruthy();
});
