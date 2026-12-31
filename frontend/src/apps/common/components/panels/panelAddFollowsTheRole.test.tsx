/** A panel offers "+ add" only where the permissions answer lets the role make that record (browser pass m29,
 *  defect 38): a rep's touches tab said "Your role does not view touch records." and still offered + add, which
 *  the server refused with 403. The reading is the one the list's + Add and a form's use (hasModelAccess). */
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { hasModelAccess as readAccess, type UserPermissions } from '@/type/permissions';

const { getRecords, getRecord, answer } = vi.hoisted(() => ({ getRecords: vi.fn(), getRecord: vi.fn(),
  answer: { permissions: null as unknown } }));
vi.mock('react-redux', () => ({ useDispatch: () => vi.fn() }));
vi.mock('@/api/wcapi', () => ({ getRecords, getRecord, saveRecord: vi.fn(), createRecord: vi.fn() }));
vi.mock('@/context/WindowManagerContext', () => ({ useWindowManager: () => ({ ensureWindow: vi.fn() }) }));
// As the hook itself does: with no options there is no + add.
vi.mock('@/hooks/usePanelAdd', () => ({
  usePanelAdd: (_model: string, opts: unknown) => ({ onAdd: opts ? vi.fn() : undefined, addCard: null }),
  usePanelOpen: () => ({}),
}));
vi.mock('./DbColumns', () => ({ DbColumns: ({ onAdd, onAssign, error }: { onAdd?: unknown; onAssign?: unknown; error?: string }) => (
  <p>{error || 'rows'}{onAdd ? <button>+ add</button> : null}{onAssign ? <button>assign</button> : null}</p>) }));
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => {
  const permissions = answer.permissions as UserPermissions | null;
  return {
    loading: false,
    viewRefusal: (m: string) => (permissions?.models[m]?.view === false ? `Your role does not view ${m} records.` : null),
    viewLimit: () => null,
    getModelPermissions: (m: string) => permissions?.models[m] || null,
    hasModelAccess: (m: string, right: 'view' | 'edit' | 'create' | 'delete') => readAccess(permissions, m, right),
  };
} }));
import { LinkedRecordsPanel } from './LinkedRecordsPanel';

const role = (models: Record<string, { view: boolean; edit: boolean; create: boolean; delete: boolean }>, is_superuser = false) =>
  ({ user_id: 1, roles: [], org_ids: { customer: [], vendor: [], manufacturer: [], employee: [] }, contact_id: 1, is_superuser, models });
const touches = () => render(<LinkedRecordsPanel linkedModel="touch" parentModel="contact" parentId={7} defaultCollapsed={false} />);

beforeEach(() => {
  getRecords.mockReset().mockResolvedValue({ results: [] });
  getRecord.mockReset().mockResolvedValue({ record: { id: 7, refs: { links: {} } } });
});
afterEach(cleanup);

it('a rep, who may neither view nor make touches, is told so and is offered no + add', async () => {
  answer.permissions = role({ touch: { view: false, edit: false, create: false, delete: false } });
  touches();
  expect(await screen.findByText(/Your role does not view touch records\./)).toBeTruthy();
  expect(screen.queryByText('+ add')).toBeNull();
});
it('a role that views touches and may not make them sees the rows and no + add', async () => {
  answer.permissions = role({ touch: { view: true, edit: false, create: false, delete: false } });
  touches();
  expect(await screen.findByText(/rows/)).toBeTruthy();
  expect(screen.queryByText('+ add')).toBeNull();
});
it('a role that may make touches is offered + add', async () => {
  answer.permissions = role({ touch: { view: true, edit: true, create: true, delete: false } });
  touches();
  expect(await screen.findByText('+ add')).toBeTruthy();
});
it('a superuser is offered + add whatever the answer holds for the model', async () => {
  answer.permissions = role({ touch: { view: true, edit: true, create: false, delete: false } }, true);
  touches();
  expect(await screen.findByText('+ add')).toBeTruthy();
});
it('a panel whose + add picks a record (a BOM line) follows the same answer', async () => {
  const bom = { model: 'item', field: 'child_item_id' };
  answer.permissions = role({ bill_of_material: { view: true, edit: true, create: false, delete: false } });
  render(<LinkedRecordsPanel linkedModel="bill_of_material" parentModel="item" parentId={7} byField="parent_item_id" pick={bom} />);
  expect(await screen.findByText(/rows/)).toBeTruthy();
  expect(screen.queryByText('+ add')).toBeNull();
  cleanup();
  answer.permissions = role({ bill_of_material: { view: true, edit: true, create: true, delete: false } });
  render(<LinkedRecordsPanel linkedModel="bill_of_material" parentModel="item" parentId={7} byField="parent_item_id" pick={bom} />);
  expect(await screen.findByText('+ add')).toBeTruthy();
});
it('where the answer does not speak of the model, + add is offered as before and the server decides', async () => {
  answer.permissions = role({});
  touches();
  expect(await screen.findByText('+ add')).toBeTruthy();
});
