/** The toolbar over the form beside a list acts on the record in the form. After Workflow, To Order, the form showed the
 *  new order while the toolbar named the quote and Delete asked to delete the quote (live test 2026-12-31). */
import { useEffect } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';

const h = vi.hoisted(() => ({ db: {} as any, saved: [] as string[], discarded: [] as string[], deleteRecord: vi.fn(), deletes: (() => true) as (model: string) => boolean, reports: {} as any, made: {} as any, workflow: {} as any, taken: true, staff: false, refreshed: [] as string[], email: vi.fn(), dispatch: vi.fn(), draft: null as any, ensureWindow: vi.fn(), closing: null as null | (() => void) }));
vi.mock('react-redux', async (original) => ({ ...(await original() as object), useDispatch: () => h.dispatch }));
vi.mock('@/context/WindowManagerContext', async (original) => ({ ...(await original() as object), useWindowManagerSafe: () => ({ ensureWindow: h.ensureWindow, updateWindowPath: vi.fn(), beforeClose: (_path: string, tell: () => void) => { h.closing = tell; return () => undefined; } }) }));
vi.mock('@/store/hooks', () => ({ useAppSelector: (f: any) => f({ auth: { isAuthenticated: true, user: { id: 1, role: 'admin', is_staff: h.staff } }, company: {} }) }));
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({ hasModelAccess: (model: string, operation: string) => operation !== 'delete' || h.deletes(model) }) }));
vi.mock('@/hooks/useDataBrowser', async (original) => ({ ...(await original() as object), useDataBrowser: () => h.db }));
vi.mock('@/hooks/useReportShortcuts', () => ({ useReportShortcuts: () => {} }));
vi.mock('@/api/wcapi', async (original) => ({ ...(await original() as object), getRecords: async () => ({ results: [] }), deleteRecord: h.deleteRecord }));
vi.mock('@/components/common/DataGrid', () => ({ default: () => null }));
vi.mock('@/components/common/FieldOrderDialog', () => ({ default: () => null }));
vi.mock('@/components/common/ReportsDialog', () => ({ default: (p: any) => { h.reports = p; return null; } }));
vi.mock('../TouchBar', () => ({ TouchBar: () => null, TOUCH_MODELS: new Set() }));
vi.mock('../MatchCandidatesPanel', () => ({ MatchCandidatesPanel: () => null }));
vi.mock('@/components/common/WorkflowSelect', () => ({ callCommand: vi.fn(), isPublisherLogin: () => false,
  WorkflowSelect: (p: any) => { h.workflow = p; return <button onClick={() => p.onComplete(h.made)}>workflow of {p.modelName} {p.record?.id}</button>; } }));
vi.mock('../emailDocuments', async (original) => ({ ...(await original() as object), emailDocuments: h.email }));
vi.mock('../dbRoutes', () => {
  const Form = ({ modelName, recordId, onRegisterActions, onRegisterDraft, draft }: any) => {
    useEffect(() => { onRegisterDraft?.(() => h.draft); }, [onRegisterDraft]);
    useEffect(() => {
      onRegisterActions({ save: () => h.saved.push(`${modelName} ${recordId}`), saveEdits: async () => { h.saved.push(`edits of ${modelName} ${recordId}`); return h.taken; },
        refresh: () => h.refreshed.push(`${modelName} ${recordId}`), cancel: () => h.discarded.push(`${modelName} ${recordId}`), mayEdit: true, ida: `${recordId}-ida` });
      return () => onRegisterActions({});
    }, [modelName, recordId]); // eslint-disable-line react-hooks/exhaustive-deps
    return <><p>form of {modelName} {recordId}</p>{draft && <p>put back: {draft.company}</p>}</>;
  };
  return { APP_DETAIL_ROUTES: {}, FORM_FOR_ANY_MODEL: Form, APP_DETAIL_COMPONENTS: {} };
});
import DataBrowser from '../DataBrowser';
import { WindowPathProvider } from '@/context/WindowPathContext';
import { WindowInFront } from '@/context/WindowInFrontContext';
import { takeClosedDraft } from '@/hooks/closedDrafts';
import { runToastAction } from '@/utils/toastActions';

const list = (model: string, id: number) => ({
  selectedModel: model, modelLabel: model, modelNames: [model], selectedId: id, selectedRecord: { id, ida: `${id}-ida` }, records: [{ id }], displayRecords: [{ id }],
  selectedRowIds: new Set(), savedViews: [], listFieldSpecs: [], detailFieldSpecs: [], visibleListFields: [], visibleDetailFields: [], allFields: [],
  fieldBehaviors: {}, fieldGroups: [], specWidths: {}, colWidths: {}, totalRecords: 1, totalPages: 1, page: 0, subsetMode: 'all', searchTerm: '',
  handleDeleteRecord: vi.fn(), handleSaveRecord: vi.fn(async () => h.taken), discardRecordEdits: vi.fn(), fetchRecords: vi.fn(), setIsDirty: vi.fn(), setSelectedId: vi.fn(), setSelectedRecord: vi.fn(), setSelectedRowIds: vi.fn(),
});
const asked: string[] = [];
beforeEach(() => {
  h.dispatch.mockReset(); h.ensureWindow.mockReset(); h.draft = null;
  h.deletes = () => true; asked.length = 0; h.saved.length = 0; h.discarded.length = 0; h.refreshed.length = 0; h.taken = true; h.staff = false; h.email.mockReset().mockResolvedValue({ sent: [{ id: 7 }], refused: [], stopped: '' }); h.deleteRecord.mockReset().mockResolvedValue({});
  vi.stubGlobal('confirm', (words: string) => { asked.push(words); return true; });
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it.each([['quote', 'order'], ['quote', 'invoice'], ['order', 'invoice'], ['order', 'purchase'], ['purchase', 'receipt']])(
  'from the %s list, the %s made is what the number, Workflow, Save, Report and Delete are for', async (from, to) => {
    h.db = list(from, 212); h.made = { [`${to}_id`]: 144 };
    render(<DataBrowser />);
    await screen.findByText(`form of ${from} 212`);
    fireEvent.click(screen.getByText(`workflow of ${from} 212`));
    await screen.findByText(`form of ${to} 144`);
    expect(screen.getByText('#144')).toBeTruthy();
    expect(screen.queryByText('#212')).toBeNull();
    expect(screen.getByText(`workflow of ${to} 144`)).toBeTruthy();
    fireEvent.click(screen.getByTitle('Save'));
    expect(h.saved).toEqual([`${to} 144`]);
    fireEvent.click(screen.getByTitle('Report / Print'));
    expect([h.reports.model, h.reports.selectedId]).toEqual([to, 144]);
    fireEvent.click(screen.getByTitle('Delete Record'));
    await waitFor(() => expect(h.deleteRecord).toHaveBeenCalledWith(to, 144));
    expect(asked[0]).toBe(`Delete ${to} 144-ida?`);
    expect(h.db.handleDeleteRecord).not.toHaveBeenCalled();
    await screen.findByText(`form of ${from} 212`);          // the made one is gone: the list's own record again
  });

it('with nothing made, Delete is for the list\'s own record', async () => {
  h.db = list('quote', 212);
  render(<DataBrowser />);
  await screen.findByText('form of quote 212');
  fireEvent.click(screen.getByTitle('Delete Record'));
  expect(h.db.handleDeleteRecord).toHaveBeenCalledTimes(1);
  expect(h.deleteRecord).not.toHaveBeenCalled();
});

// Warehouse, production, rep and sales were offered both, and the server refuses them (live test 2026-12-31).
it('a role that may not delete the model is offered neither Delete nor Del Sel', async () => {
  h.db = { ...list('cash', 98), selectedRowIds: new Set([98]) };
  const { unmount } = render(<DataBrowser />);
  await screen.findByText('form of cash 98');
  expect([!!screen.queryByTitle('Delete Record'), !!screen.queryByTitle('Delete Selected')]).toEqual([true, true]);
  unmount();
  h.deletes = () => false;
  render(<DataBrowser />);
  await screen.findByText('form of cash 98');
  expect([!!screen.queryByTitle('Delete Record'), !!screen.queryByTitle('Delete Selected')]).toEqual([false, false]);
});

it('Delete is offered by the right on the model shown, not the list\'s', async () => {
  h.deletes = (model) => model === 'quote';
  h.db = list('quote', 212); h.made = { order_id: 144 };
  render(<DataBrowser />);
  await screen.findByText('form of quote 212');
  expect(screen.queryByTitle('Delete Record')).toBeTruthy();
  fireEvent.click(screen.getByText('workflow of quote 212'));
  await screen.findByText('form of order 144');
  expect(screen.queryByTitle('Delete Record')).toBeNull();
});

// Discard selected the same record again, which changed nothing: the edit stayed on the form (live test 2027-01-01).
it('Discard, the button or Cmd+Z, has the form shown drop its edits, and the record stays open', async () => {
  h.db = list('customer', 5611);
  render(<DataBrowser />);
  await screen.findByText('form of customer 5611');
  fireEvent.click(screen.getByTitle('Discard Changes'));
  expect(h.discarded).toEqual(['customer 5611']);
  fireEvent.keyDown(document.body, { key: 'z', metaKey: true });
  expect(h.discarded).toEqual(['customer 5611', 'customer 5611']);
  expect(h.db.setSelectedId).not.toHaveBeenCalled();
  expect(h.db.discardRecordEdits).not.toHaveBeenCalled();
});

// One Cmd+Z dropped everything typed on the form, with no message and no way back (live test 2027-01-01).
const offered = () => h.dispatch.mock.calls.map(([a]) => a.payload).filter((t: any) => t?.action);
const zed = () => fireEvent.keyDown(document.body, { key: 'z', metaKey: true });
it.each(['Cmd+Z', 'Discard'])('%s says the edits were discarded, and Undo puts them back on the form', async (way) => {
  h.db = list('customer', 5611); h.draft = { id: 5611, ida: 'CUST-03', version: 1, company: 'typed' };
  render(<DataBrowser />);
  await screen.findByText('form of customer 5611');
  if (way === 'Cmd+Z') zed(); else fireEvent.click(screen.getByTitle('Discard Changes'));
  expect(h.discarded).toEqual(['customer 5611']);
  expect(offered()).toMatchObject([{ message: 'Edits to customer CUST-03 were discarded', action: { label: 'Undo' } }]);
  act(() => runToastAction(offered()[0].action.id));
  expect(screen.getByText('put back: typed')).toBeTruthy();
});

it('Undo after the list has moved on opens the record by itself with the edits', async () => {
  h.db = list('customer', 5611); h.draft = { id: 5611, ida: 'CUST-03', version: 1, company: 'typed' };
  const { rerender } = render(<DataBrowser />);
  await screen.findByText('form of customer 5611');
  zed();
  h.db = list('vendor', 9);
  rerender(<DataBrowser />);
  await screen.findByText('form of vendor 9');
  act(() => runToastAction(offered()[0].action.id));
  expect(h.ensureWindow).toHaveBeenCalledWith('/customer/5611', 'customer CUST-03');
  expect(takeClosedDraft('customer', 5611)).toMatchObject({ company: 'typed' });
  expect(screen.queryByText('put back: typed')).toBeNull();
});

it('nothing typed: nothing is said', async () => {
  h.db = list('customer', 5611);
  render(<DataBrowser />);
  await screen.findByText('form of customer 5611');
  zed();
  expect(offered()).toEqual([]);
});

it('the staff field grid\'s edits come back too', async () => {
  window.history.pushState({}, '', '/db?view=detail');
  const edited = { id: 157, ida: '157-so', terms: 'typed' };
  h.db = { ...list('order', 157), selectedRecord: edited, isDirty: true, currentCollapsed: [], detailRowSizes: {}, validationErrors: {} };
  h.staff = true;
  render(<DataBrowser />);
  fireEvent.click(await screen.findByTitle('Discard Changes'));
  expect(h.db.discardRecordEdits).toHaveBeenCalled();
  act(() => runToastAction(offered()[0].action.id));
  expect(h.db.setSelectedRecord).toHaveBeenCalledWith(edited);
  expect(h.db.setIsDirty).toHaveBeenLastCalledWith(true);
  window.history.pushState({}, '', '/');
});

// The x of the list's tab dropped what was typed in the field grid, without a word (fix-live3, left open).
it.each([true, false])('the x of the list\'s tab offers the field grid\'s edits back on the record\'s page (typed: %s)', async (typed) => {
  window.history.pushState({}, '', '/db?view=detail');
  const edited = { id: 157, ida: '157-so', version: 1, terms: 'typed' };
  h.db = { ...list('order', 157), selectedRecord: edited, isDirty: typed, currentCollapsed: [], detailRowSizes: {}, validationErrors: {} };
  h.staff = true;
  const { unmount } = render(<WindowPathProvider value="/order"><DataBrowser /></WindowPathProvider>);
  await screen.findByTitle('Discard Changes');
  h.closing?.();                             // as closeWindow does, then the page goes
  unmount();
  window.history.pushState({}, '', '/');
  if (!typed) { expect(offered()).toEqual([]); return; }
  expect(offered()).toMatchObject([{ message: 'Edits to order 157-so were not saved', action: { label: 'Undo' } }]);
  act(() => runToastAction(offered()[0].action.id));
  expect(h.ensureWindow).toHaveBeenCalledWith('/order/157', 'order 157-so');
  expect(takeClosedDraft('order', 157)).toEqual(edited);
});

it('Undo of a Discard after the list\'s tab was closed opens the record\'s page with the edits', async () => {
  h.db = list('customer', 5611); h.draft = { id: 5611, ida: 'CUST-03', version: 1, company: 'typed' };
  const { unmount } = render(<DataBrowser />);
  await screen.findByText('form of customer 5611');
  zed();
  unmount();
  act(() => runToastAction(offered()[0].action.id));
  expect(h.ensureWindow).toHaveBeenCalledWith('/customer/5611', 'customer CUST-03');
  expect(takeClosedDraft('customer', 5611)).toMatchObject({ company: 'typed' });
});

it('Cmd+Z in the page in front leaves the edits of a list behind it', async () => {
  h.db = list('customer', 5611);
  render(<WindowInFront.Provider value={false}><DataBrowser /></WindowInFront.Provider>);
  await screen.findByText('form of customer 5611');
  fireEvent.keyDown(document.body, { key: 'z', metaKey: true });
  expect(h.discarded).toEqual([]);
});

// The list behind "+ Add"'s new window answered the keys meant for the new record (live walk 2027-01-01).
it('a list behind another window answers none of its keys: no Save, print, model picker or close', async () => {
  h.db = list('customer', 5611); h.reports = {};
  const at = (front: boolean) => <WindowInFront.Provider value={front}><DataBrowser /></WindowInFront.Provider>;
  const press = () => { for (const key of [{ key: 's', metaKey: true }, { key: 'p', metaKey: true }, { key: 'Escape' }]) fireEvent.keyDown(document.body, key); };
  const { rerender } = render(at(false));
  await screen.findByText('form of customer 5611');
  press();
  expect(h.saved).toEqual([]);
  expect(h.reports.open).toBeFalsy();
  expect(h.db.setSelectedId).not.toHaveBeenCalled();
  rerender(at(true));                        // in front again, it does
  press();
  expect(h.saved).toEqual(['customer 5611']);
  expect(h.reports.open).toBeTruthy();
  expect(h.db.setSelectedId).toHaveBeenCalledWith(null);
});

// Beside a list nothing typed was saved before a command, whichever it was (live test 2027-01-01).
it.each([true, false])('Workflow beside a list saves the edits of the form shown first, and is told when they are refused (taken: %s)', async (taken) => {
  h.db = list('order', 157); h.taken = taken;
  render(<DataBrowser />);
  await screen.findByText('form of order 157');
  expect(await h.workflow.onSaveFirst()).toBe(taken);
  expect(h.saved).toEqual(['edits of order 157']);
  h.workflow.onRefresh();                    // and a command that rewrote the record has the form read it again
  expect(h.refreshed).toEqual(['order 157']);
});

it('in the staff field grid, whose edits are in the list\'s record, Workflow saves those first', async () => {
  window.history.pushState({}, '', '/db?view=detail');
  h.db = { ...list('order', 157), isDirty: true, currentCollapsed: [], detailRowSizes: {}, validationErrors: {} };
  h.taken = false; h.staff = true;
  render(<DataBrowser />);
  await screen.findByText('workflow of order 157');
  expect(screen.queryByText('form of order 157')).toBeNull();
  expect(await h.workflow.onSaveFirst()).toBe(false);
  expect(h.db.handleSaveRecord).toHaveBeenCalledTimes(1);
  window.history.pushState({}, '', '/');
});

it.each([[true, [[['invoice', [169]]], 1]], [false, [[], 0]]])('emailing the open record saves its edits first (taken: %s)', async (taken, [sent]) => {
  h.db = list('invoice', 169); h.taken = taken;
  vi.stubGlobal('alert', () => undefined);
  render(<DataBrowser />);
  await screen.findByText('form of invoice 169');
  fireEvent.click(screen.getByTitle('Report / Print'));
  await waitFor(() => expect(h.reports.context).toBe('detail'));
  h.reports.onExecuteReport({ name: 'Email Invoice to Customer', config: { action: 'email_documents' } });
  await waitFor(() => expect(h.saved).toEqual(['edits of invoice 169']));
  await new Promise((r) => setTimeout(r, 0));
  expect(h.email.mock.calls).toEqual(sent);
});

it('offers no Related button: a record shows its related records as panels', async () => {
  h.db = list('invoice', 212);
  render(<DataBrowser />);
  await screen.findByText('form of invoice 212');
  expect(screen.getByText('Reassign')).toBeTruthy();
  expect(screen.queryByText('Related')).toBeNull();
});
