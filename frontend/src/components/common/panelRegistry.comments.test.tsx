/** A comment is stored once, by the record's Save, and Discard takes it back. Each letter typed sent a save of the whole
 *  comment list (27 for 26 letters on a locked invoice), so half a public comment was stored before the person was done
 *  (live test 2027-01-01). The same on a document that is not locked. */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';

const dispatch = vi.hoisted(() => () => undefined);
const api = vi.hoisted(() => ({ getRecord: vi.fn(), saveRecord: vi.fn(), saveTransactionWithLines: vi.fn() }));
vi.mock('@/api/wcapi', async (real) => ({ ...(await real() as object), ...api }));
vi.mock('react-redux', async (real) => ({ ...(await real() as object), useDispatch: () => dispatch }));
vi.mock('@/hooks/useEditHold', () => ({ useEditHold: () => ({ heldBy: null, touch: () => {}, forget: () => {} }) }));
vi.mock('@/hooks/useAddRecord', () => ({ useAddRecord: () => vi.fn() }));
vi.mock('@/utils/jsonLimits', () => ({ jsonLimitsLoaded: () => null, loadJsonLimits: () => Promise.resolve(null),
  checkJsonLimits: () => [], describeJsonLimitProblems: () => '' }));
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({ canViewField: () => true, canEditField: () => true }) }));
import { useRecordForm } from '@/hooks/useRecordForm';
import { renderPanel } from './panelRegistry';

const LAYOUT: any = { model: 'invoice', family: 'transaction', sections: [{ type: 'line_card' }], edit_rules: { closed_statuses: ['void'] } };
const WORDS = 'Live4 comment while locked';
const EARLIER = { user: 'Pat', mgs: 'earlier', time: 'then', user_id: 2 };

const Page = () => {
  const form = useRecordForm({ modelName: 'invoice', recordId: 169, layout: LAYOUT, autoEdit: true });
  if (!form.data || !form.currentData) return null;
  return (<>
    <button onClick={() => void form.save()}>save</button>
    <button onClick={form.cancel}>discard</button>
    {renderPanel('comments', { modelName: 'invoice', recordId: 169, data: form.currentData, isEditing: form.isEditing,
      onFieldChange: form.setField, onRefresh: form.fetchData } as any)}
  </>);
};
const type = async () => {
  render(<Page />);
  fireEvent.click(await screen.findByTitle('Add public comment'));
  const box = () => screen.getAllByRole('textbox').slice(-1)[0];
  for (let n = 1; n <= WORDS.length; n += 1) fireEvent.change(box(), { target: { value: WORDS.slice(0, n) } });
  await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
};

beforeEach(() => { Object.values(api).forEach((f) => f.mockReset()); api.saveRecord.mockResolvedValue({}); });
afterEach(cleanup);

describe.each(['locked', 'released'])('a comment typed on a %s invoice', (status) => {
  beforeEach(() => api.getRecord.mockResolvedValue({ may_edit: true,
    record: { id: 169, version: 4, status, totals: { total: 0 }, lines: [], comments: { public: [EARLIER] } } }));

  it('is sent once, whole, by Save, with nothing else of the document', async () => {
    await type();
    expect(api.saveRecord).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('save'));
    await waitFor(() => expect(api.saveRecord).toHaveBeenCalledTimes(1));
    const [model, body] = api.saveRecord.mock.calls[0];
    expect([model, body.id, body.version, body.comments.public]).toEqual(['invoice', 169, 4, [EARLIER, { mgs: WORDS }]]);
    expect(Object.keys(body).filter((k) => !k.startsWith('_')).sort()).toEqual(['comments', 'id', 'version']);
  });

  it('is gone with Discard, and nothing was sent', async () => {
    await type();
    fireEvent.click(screen.getByText('discard'));
    await waitFor(() => expect(screen.queryByDisplayValue(WORDS)).toBeNull());
    expect(screen.getByDisplayValue('earlier')).toBeTruthy();
    expect(api.saveRecord).not.toHaveBeenCalled();
  });
});
