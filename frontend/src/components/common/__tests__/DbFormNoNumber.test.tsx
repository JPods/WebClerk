// @vitest-environment jsdom
// /order/new and /item/new, typed in the address bar, stayed at "Loading order..." for good (live test 2027-01-01): the
// word is no record's number, so nothing was read and nothing ended the wait.
import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

const getRecord = vi.hoisted(() => vi.fn());
const dispatch = vi.hoisted(() => () => undefined);
vi.mock('@/api/wcapi', async (real) => ({ ...(await real() as object), getRecord }));
vi.mock('react-redux', async (real) => ({ ...(await real() as object), useDispatch: () => dispatch,
  useSelector: (pick: (s: unknown) => unknown) => { try { return pick({ auth: { user: { id: 1, role: 'admin' } }, company: {} }); } catch { return undefined; } } }));
vi.mock('@/context/WindowManagerContext', () => { const w = { ensureWindow: vi.fn(), closeWindow: vi.fn() }; return { useWindowManager: () => w }; });
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({ hasModelAccess: () => true, canViewField: () => true, canEditField: () => true }) }));
vi.mock('@/hooks/useModelBehaviors', () => ({ useModelBehaviors: () => ({}) }));
const LAYOUT = vi.hoisted(() => ({ layout: { model: 'order', family: 'transaction', sections: [], edit_rules: {} }, loading: false, error: null, invalidate: () => {} }));
vi.mock('@/hooks/useDetailLayout', () => ({ useDetailLayout: () => LAYOUT }));
import { DbForm } from '../DbForm';

afterEach(cleanup);

it.each(['order', 'item'])('/%s/new says there is no such record and where a new one is made, and reads nothing', async (model) => {
  render(<MemoryRouter initialEntries={[`/${model}/new`]}><Routes><Route path={`/${model}/:id`} element={<DbForm modelName={model} />} /></Routes></MemoryRouter>);
  expect(await screen.findByText(`"new" is not the number of a record. To make a new ${model}, choose Add New Record on the ${model} list.`)).toBeTruthy();
  expect(screen.queryByText(/Loading/)).toBeNull();
  expect(getRecord).not.toHaveBeenCalled();
});
