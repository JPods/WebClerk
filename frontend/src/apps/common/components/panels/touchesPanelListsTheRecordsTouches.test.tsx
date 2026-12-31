/** A record's TOUCHES panel lists the touches that are its own (browser pass m29, defect 39). The touch dialog
 *  files a touch by the touch's own fields (contact_id; org_model and org_id; action_id) and the badge counts by
 *  them, while the panel listed only the parent's refs.links.touch: a logged touch raised the count and the panel
 *  read "TOUCHES (0) … No touches linked". The panel and the badge now read by the same fields (utils/touchesOf),
 *  and the panel keeps the touches linked by hand. */
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';

const { getRecords, getRecord } = vi.hoisted(() => ({ getRecords: vi.fn(), getRecord: vi.fn() }));
vi.mock('react-redux', () => ({ useDispatch: () => vi.fn() }));
vi.mock('@/api/wcapi', () => ({ getRecords, getRecord, saveRecord: vi.fn(), createRecord: vi.fn() }));
vi.mock('@/context/WindowManagerContext', () => ({ useWindowManager: () => ({ ensureWindow: vi.fn() }) }));
vi.mock('@/hooks/usePanelAdd', () => ({ usePanelAdd: () => ({}), usePanelOpen: () => ({}) }));
vi.mock('./DbColumns', () => ({ DbColumns: ({ data, emptyMessage, sectionLabel }: { data: { id: number; subject: string }[]; emptyMessage: string; sectionLabel: string }) => (
  <p data-testid="panel">{`${sectionLabel} (${data.length}) `}{data.length ? data.map((r) => `${r.id}:${r.subject}`).join(' | ') : emptyMessage}</p>) }));
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({ loading: false, viewRefusal: () => null,
  viewLimit: () => null, getModelPermissions: () => null, hasModelAccess: () => true }) }));
import { LinkedRecordsPanel } from './LinkedRecordsPanel';
import { TouchBadge } from '@/pages/admin/TouchBadge';
import { touchesOf } from '@/utils/touchesOf';

type Touch = { id: number; subject: string; contact_id?: number; org_id?: number; org_model?: string; action_id?: number };
let touches: Touch[] = [];
let links: Record<string, { id: number }[]> = {};

/** The server's list, as far as these tests need it: a touch matches when every field asked for is its own. */
const answer = async (model: string, params: Record<string, unknown> = {}) => {
  if (model !== 'touch') return { results: [] };
  if (params.id__in) return { results: touches.filter((t) => String(params.id__in).split(',').includes(String(t.id))) };
  const asked = Object.entries(params).filter(([k]) => k !== 'limit');
  return { results: touches.filter((t) => asked.every(([k, v]) => (t as Record<string, unknown>)[k] === v)) };
};
const touchReads = () => getRecords.mock.calls.filter((c) => c[0] === 'touch').map((c) => c[1]);
const panel = (parentModel: string, parentId: number) =>
  render(<LinkedRecordsPanel linkedModel="touch" parentModel={parentModel} parentId={parentId} defaultCollapsed={false} />);
const shown = () => screen.getByTestId('panel').textContent;

beforeEach(() => {
  touches = []; links = {};
  getRecords.mockReset().mockImplementation(answer);
  getRecord.mockReset().mockImplementation(async () => ({ record: { id: 1, refs: { links } } }));
});
afterEach(cleanup);

it("a customer's panel lists the touch logged on it in the touch dialog, which no link names", async () => {
  touches = [{ id: 58, subject: 'Called about the order', contact_id: 4288, org_model: 'customer', org_id: 5613 },
    { id: 59, subject: 'Another customer', contact_id: 9, org_model: 'customer', org_id: 5611 },
    { id: 60, subject: 'A vendor of the same number', org_model: 'vendor', org_id: 5613 }];
  panel('customer', 5613);
  await waitFor(() => expect(shown()).toBe('Touches (1) 58:Called about the order'));
  expect(touchReads()).toEqual([{ org_id: 5613, org_model: 'customer', limit: 500 }]);
});
it("a contact's panel lists the touches that name it as their contact", async () => {
  touches = [{ id: 58, subject: 'Called', contact_id: 4288, org_model: 'customer', org_id: 5613 },
    { id: 59, subject: 'Someone else', contact_id: 41 }];
  panel('contact', 4288);
  await waitFor(() => expect(shown()).toBe('Touches (1) 58:Called'));
  expect(touchReads()).toEqual([{ contact_id: 4288, limit: 500 }]);
});
it("an Action's panel lists the touches made from it", async () => {
  touches = [{ id: 7, subject: 'Follow-up', action_id: 23 }, { id: 8, subject: 'Other', action_id: 24 }];
  panel('action', 23);
  await waitFor(() => expect(shown()).toBe('Touches (1) 7:Follow-up'));
});
it('a touch linked by hand is listed with the record\'s own, and one that is both is listed once', async () => {
  touches = [{ id: 58, subject: 'Own and linked', org_model: 'customer', org_id: 5613 },
    { id: 70, subject: 'Linked by hand', org_model: 'customer', org_id: 2 },
    { id: 71, subject: 'Own only', org_model: 'customer', org_id: 5613 }];
  links = { touch: [{ id: 58 }, { id: 70 }] };
  panel('customer', 5613);
  await waitFor(() => expect(shown()).toBe('Touches (3) 58:Own and linked | 71:Own only | 70:Linked by hand'));
  expect(touchReads()).toEqual([{ org_id: 5613, org_model: 'customer', limit: 500 }, { id__in: '70', limit: 100 }]);
});
it('with none of its own and none linked it says so', async () => {
  panel('customer', 5613);
  await waitFor(() => expect(shown()).toBe('Touches (0) No touches linked'));
});
it('a record no field of a touch names (an order) lists its linked touches, as before', async () => {
  touches = [{ id: 70, subject: 'Linked', org_model: 'customer', org_id: 2 }];
  links = { touch: [{ id: 70 }] };
  panel('order', 5);
  await waitFor(() => expect(shown()).toBe('Touches (1) 70:Linked'));
  expect(touchReads()).toEqual([{ id__in: '70', limit: 100 }]);
});
it('a panel of another model is read by its links only', async () => {
  links = { document: [{ id: 3 }] };
  render(<LinkedRecordsPanel linkedModel="document" parentModel="customer" parentId={5613} />);
  await waitFor(() => expect(getRecords.mock.calls.some((c) => c[0] === 'document')).toBe(true));
  expect(getRecords.mock.calls.filter((c) => c[0] === 'document').map((c) => c[1])).toEqual([{ id__in: '3', limit: 100 }]);
});
it('the badge counts by the same fields the panel lists by', async () => {
  touches = [{ id: 58, subject: 'a', contact_id: 4288, org_model: 'customer', org_id: 5613 },
    { id: 59, subject: 'b', contact_id: 4288, org_model: 'customer', org_id: 5611 }];
  render(<TouchBadge model="customer" recordId={5613} />);
  expect(await screen.findByText(/📞 1/)).toBeTruthy();
  expect(touchReads()).toEqual([{ limit: 200, ...touchesOf('customer', 5613) }]);
  cleanup(); getRecords.mockClear();
  render(<TouchBadge model="contact" recordId={4288} />);
  expect(await screen.findByText(/📞 2/)).toBeTruthy();
  expect(touchReads()).toEqual([{ limit: 200, contact_id: 4288 }]);
});
it('the badge on a document, and on a record with only a contact, counts as it did', async () => {
  render(<TouchBadge model="order" recordId={5} contactId={9} />);
  await waitFor(() => expect(touchReads()).toEqual([{ limit: 200, linkage_id: 5 }]));
  cleanup(); getRecords.mockClear();
  render(<TouchBadge model="project" recordId={5} contactId={9} />);
  await waitFor(() => expect(touchReads()).toEqual([{ limit: 200, contact_id: 9 }]));
});
