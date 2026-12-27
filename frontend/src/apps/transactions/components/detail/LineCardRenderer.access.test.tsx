/** The line tools a login is offered are the ones its role can read: with cost and margin withheld,
 *  the margin view drew cost $0.00 and margin 100% (2026-12-26). A rep reads both (Q741). */
import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render } from '@testing-library/react';

const { role } = vi.hoisted(() => ({ role: { edits: [] as string[], given: {} as any, fields: [] as string[], hidden: [] as string[], panel: 'margin' } }));
vi.mock('react-redux', () => ({ useDispatch: () => vi.fn() }));
vi.mock('@/store/hooks', () => ({ useAppSelector: () => ({ role: 'any', is_staff: true }) }));
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({ loading: false,
  canViewField: (_m: string, f: string) => role.fields.includes(f),
  canEditField: (_m: string, f: string) => role.edits.includes(f),
  viewRefusal: (m: string) => (role.hidden.includes(m) ? 'no' : null) }) }));
vi.mock('@/context/WindowManagerContext', () => ({ useWindowManager: () => ({ ensureWindow: vi.fn() }) }));
vi.mock('@/hooks/useLineCard', async (original) => ({ ...(await original() as object), useLineCard: (options: any) => (role.given = options, {
  records: [{ id: 1, _itemId: 5 }], richColumns: [], colWidths: {}, colorRules: [], fieldBehaviors: {}, canEdit: false, isSellSide: true, activePanel: role.panel, togglePanel: vi.fn(),
  selectedLineIds: new Set(), selectedId: 1, selectedLineRecord: { _itemId: 5 }, inventoryItemIds: [], setSelectedId: vi.fn(), setSelectedLineIds: vi.fn(),
  showCommission: false, setShowCommission: vi.fn() }) }));
vi.mock('@/components/common/DataGrid', () => ({ default: (p: any) => <div>{p.footerBar}{p.footer}{p.panelContent}{p.children}</div> }));
vi.mock('../panels/MarginPanel', () => ({ default: () => <p>the margin view</p> }));
import LineCardRenderer from './LineCardRenderer';

afterEach(cleanup);
const draw = () => render(<LineCardRenderer section={{ type: 'line_card', family: 'sell' } as any} modelName="order" isEditing={false} isLocked={false}
  data={{ id: 3, lines: [{ id: 1, item: { item_id: 5 }, totals: { amount: 100 } }] }} onLinesChange={vi.fn()} />);
const offered = (c: HTMLElement) => [...c.querySelectorAll('[data-wc-subpanel]')].map((b) => b.getAttribute('data-wc-subpanel'));

it('a role that reads no cost is offered no margin view, and shown none that was open', () => {
  Object.assign(role, { fields: ['lines.totals.amount'], hidden: ['item_xref'] });
  const { container, queryByText } = draw();
  expect(offered(container)).toEqual(['inventory', 'spec']);
  expect(queryByText('the margin view')).toBeNull();
});

it('a role that reads both is offered it', () => {
  Object.assign(role, { fields: ['lines.totals.cost', 'lines.totals.margin'], hidden: [] });
  const { container, getByText } = draw();
  expect(offered(container)).toEqual(['inventory', 'spec', 'xref', 'margin']);
  fireEvent.click(getByText('M'));
  expect(getByText('the margin view')).toBeTruthy();
});

it('a line commission is edited only by a role that may edit it', () => {
  Object.assign(role, { edits: ['lines.quantity.active'] });
  draw();
  expect(role.given.editsCommission).toBe(false);
  cleanup();
  Object.assign(role, { edits: ['lines.commission.reps'] });
  draw();
  expect(role.given.editsCommission).toBe(true);
});

it('the commission columns are offered by what the role reads, not by a staff tick-box', () => {
  Object.assign(role, { fields: ['lines.commission.reps'], hidden: [] });
  expect(draw().queryByTitle('Commission columns (C)')).toBeTruthy();
  cleanup();
  Object.assign(role, { fields: ['lines.totals.amount'] });
  expect(draw().queryByTitle('Commission columns (C)')).toBeNull();
});
