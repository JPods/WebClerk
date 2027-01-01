// @vitest-environment jsdom
// The record's toolbar stays while the record is read again. A command that opens a dialog (Add Time, Unapply, Refund
// card) saves what is typed first; that save read the record again, the form showed "Loading" in place of everything, and
// the Workflow list that was to open the dialog was gone: the edit was saved and no dialog came.
import { useEffect, useState } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

const api = vi.hoisted(() => ({ getRecord: vi.fn(), saveRecord: vi.fn() }));
const dispatch = vi.hoisted(() => () => undefined);
vi.mock('@/api/wcapi', async (real) => ({ ...(await real() as object), ...api }));
vi.mock('react-redux', async (real) => ({ ...(await real() as object), useDispatch: () => dispatch,
  useSelector: (f: any) => { try { return f({ auth: { user: { id: 1, role: 'admin' } }, company: {} }); } catch { return undefined; } } }));
vi.mock('@/context/WindowManagerContext', () => { const w = { ensureWindow: vi.fn(), closeWindow: vi.fn() }; return { useWindowManager: () => w }; });
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({ hasModelAccess: () => true, canViewField: () => true, canEditField: () => true }) }));
vi.mock('@/hooks/useEditHold', () => ({ useEditHold: () => ({ heldBy: null, touch: () => {}, forget: () => {} }) }));
vi.mock('@/hooks/useAddRecord', () => ({ useAddRecord: () => vi.fn() }));
vi.mock('@/hooks/useModelBehaviors', () => ({ useModelBehaviors: () => ({}) }));
const LAYOUT = vi.hoisted(() => ({ layout: { model: 'rep', family: 'org', sections: [{ type: 'header', columns: [] }, { type: 'json_tree' }], edit_rules: {} }, loading: false, error: null, invalidate: () => {} }));
vi.mock('@/hooks/useDetailLayout', () => ({ useDetailLayout: () => LAYOUT }));
vi.mock('@/apps/transactions/components/detail/HeaderRenderer', () => ({ default: ({ onChange, data }: any) => <button onClick={() => onChange('name', 'typed')}>name {data.name}</button> }));
vi.mock('@/apps/transactions/components/detail/JsonSectionRenderer', () => ({ default: () => null }));
vi.mock('@/components/common/DetailToolbar', () => {
  const Toolbar = ({ onWorkflowSaveFirst, isEditing, onEdit }: any) => {
    const [dialog, setDialog] = useState(false);
    useEffect(() => () => setDialog(false), []);
    return (<>{!isEditing && <button onClick={onEdit}>edit</button>}
      <button onClick={async () => { if (await onWorkflowSaveFirst()) setDialog(true); }}>add time</button>{dialog && <p>dialog</p>}</>);
  };
  return { default: Toolbar, DetailToolbar: Toolbar };
});
import { DbForm } from '../DbForm';

beforeEach(() => {
  let stored = 'stored';
  api.saveRecord.mockReset().mockImplementation(async (_m: string, body: any) => { stored = body.name; return {}; });
  api.getRecord.mockReset().mockImplementation(async () => { await new Promise((r) => setTimeout(r, 10)); return { record: { id: 7, version: 1, name: stored }, may_edit: true }; });
});
afterEach(cleanup);

it('a dialog that waits for the save opens, and the form shows the record as saved', async () => {
  render(<MemoryRouter><DbForm modelName="rep" recordId={7} /></MemoryRouter>);
  fireEvent.click(await screen.findByText('edit'));
  fireEvent.click(screen.getAllByText('name stored')[0]);
  await waitFor(() => expect(screen.getAllByText('name typed').length).toBeGreaterThan(0));
  fireEvent.click(screen.getByText('add time'));
  await waitFor(() => expect(screen.getByText('dialog')).toBeTruthy());
  expect(api.saveRecord).toHaveBeenCalledWith('rep', { id: 7, version: 1, name: 'typed' });
  expect(screen.getAllByText('name typed').length).toBeGreaterThan(0);
});
