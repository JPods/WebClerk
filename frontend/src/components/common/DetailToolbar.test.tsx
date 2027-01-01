import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('react-redux', () => ({ useDispatch: () => vi.fn() }));
vi.mock('@/store/slices/toastSlice', () => ({ showToast: (x: unknown) => x }));
vi.mock('@/context/FormattingContext', () => ({ useFormatting: () => ({}) }));
vi.mock('@/components/print/UniversalPrint', () => ({ openUniversalPrint: vi.fn() }));
vi.mock('@/apps/transactions/components/detail/TransactionPrint', () => ({ openPrintWindow: vi.fn() }));
// The reports as GET /wcapi/report/ answers them: config.params_from_record is not handed to a reader.
const REPORTS: Record<string, any> = {
  email: { name: 'Email Invoice to Customer', config: { action: 'email_documents', params: { model: 'invoice' }, confirm: 'Email this invoice to its contact now?' } },
  list: { name: 'Inventory Adjustment List', config: { action: 'inventory_adjustment_list', download: true, download_ext: 'csv', download_mime: 'text/csv', download_field: 'content' } },
};
vi.mock('./PrintReportDropdown', () => ({ default: ({ onSelect }: any) => (
  <>{Object.keys(REPORTS).map((k) => <button key={k} onClick={() => onSelect(REPORTS[k])}>{k}</button>)}</>) }));
vi.mock('@/utils/downloadText', () => ({ downloadText: vi.fn() }));
vi.mock('./WorkflowSelect', () => ({ WorkflowSelect: () => null }));
vi.mock('@/api/wcapi', () => ({ manageAction: vi.fn(), getRecords: () => Promise.resolve({ results: [] }) }));
import { manageAction } from '@/api/wcapi';
import DetailToolbar from './DetailToolbar';

afterEach(cleanup);
const edit = () => screen.queryByTitle('Edit this record');

describe('DetailToolbar Edit', () => {
  it('opens a record that is read and may be edited', () => {
    const onEdit = vi.fn();
    render(<DetailToolbar modelName="order" data={{ id: 1 }} canEdit isEditing={false} onEdit={onEdit} />);
    fireEvent.click(edit()!);
    expect(onEdit).toHaveBeenCalledTimes(1);
  });
  it('is not there while editing, nor where the record may not be edited', () => {
    render(<DetailToolbar modelName="order" data={{ id: 1 }} canEdit isEditing onEdit={vi.fn()} />);
    expect(edit()).toBeNull();
    cleanup();
    render(<DetailToolbar modelName="order" data={{ id: 1 }} canEdit={false} isEditing={false} onEdit={vi.fn()} />);
    expect(edit()).toBeNull();
  });
});

describe('DetailToolbar: a report that acts on a selection is run on the open record', () => {
  it('emails the open invoice by naming it, asks in the report\'s own words, then reads the record again', async () => {
    vi.mocked(manageAction).mockReset().mockResolvedValue({ sent: [{ id: 5, ida: '1005' }], refused: [] } as any);
    const ask = vi.spyOn(window, 'confirm').mockReturnValue(true);
    const [refresh, done] = [vi.fn(), vi.fn()];
    const show = (isEditing: boolean) => render(<DetailToolbar modelName="invoice" data={{ id: 5 }} isEditing={isEditing}
      onWorkflowRefresh={refresh} onWorkflowComplete={done} />);
    show(false);
    fireEvent.click(screen.getByText('email'));
    await waitFor(() => expect(refresh).toHaveBeenCalledTimes(1));
    expect(ask).toHaveBeenCalledWith('Email this invoice to its contact now?');
    expect(manageAction).toHaveBeenCalledTimes(1);
    expect(manageAction).toHaveBeenCalledWith('email_documents', { model: 'invoice', ids: [5] });
    expect(done).toHaveBeenCalledWith(expect.objectContaining({ message: '1 invoice emailed.', type: 'success' }));
    cleanup();
    show(true);                              // never over unsaved edits
    fireEvent.click(screen.getByText('email'));
    await waitFor(() => expect(done).toHaveBeenCalledTimes(2));
    expect(refresh).toHaveBeenCalledTimes(1);
    ask.mockRestore();
  });

  it('says why a document was not emailed, as the list does', async () => {
    vi.mocked(manageAction).mockReset().mockResolvedValue({ sent: [], refused: [{ id: 5, ida: '1005', message: 'Invoice 1005 was not emailed: it is planned, not released. Release it first.' }] } as any);
    const ask = vi.spyOn(window, 'confirm').mockReturnValue(true);
    const done = vi.fn();
    render(<DetailToolbar modelName="invoice" data={{ id: 5 }} isEditing={false} onWorkflowComplete={done} />);
    fireEvent.click(screen.getByText('email'));
    await waitFor(() => expect(done).toHaveBeenCalledTimes(1));
    expect(done.mock.calls[0][0]).toMatchObject({ type: 'error' });
    expect(done.mock.calls[0][0].message).toContain('it is planned, not released');
    ask.mockRestore();
  });

  it.each([true, false])('saves what is typed before it emails, and emails nothing when that is refused (taken: %s)', async (taken) => {
    vi.mocked(manageAction).mockReset().mockResolvedValue({ sent: [{ id: 5, ida: '1005' }], refused: [] } as any);
    const ask = vi.spyOn(window, 'confirm').mockReturnValue(true);
    const saveFirst = vi.fn(async () => { expect(manageAction).not.toHaveBeenCalled(); return taken; });
    render(<DetailToolbar modelName="invoice" data={{ id: 5 }} isEditing onWorkflowSaveFirst={saveFirst} />);
    fireEvent.click(screen.getByText('email'));
    await waitFor(() => expect(saveFirst).toHaveBeenCalledTimes(1));
    await new Promise((r) => setTimeout(r, 0));
    expect(manageAction).toHaveBeenCalledTimes(taken ? 1 : 0);
    ask.mockRestore();
  });

  it('sends nothing when the person answers no', async () => {
    vi.mocked(manageAction).mockReset();
    const ask = vi.spyOn(window, 'confirm').mockReturnValue(false);
    render(<DetailToolbar modelName="invoice" data={{ id: 5 }} isEditing={false} />);
    fireEvent.click(screen.getByText('email'));
    await waitFor(() => expect(ask).toHaveBeenCalled());
    expect(manageAction).not.toHaveBeenCalled();
    ask.mockRestore();
  });

  it('downloads the Inventory Adjustment List of the open item', async () => {
    vi.mocked(manageAction).mockReset().mockResolvedValue({ content: 'a,b', filename: 'adjust.csv', items: 1, parts: 0 } as any);
    const ask = vi.spyOn(window, 'prompt').mockReturnValue('n');
    const done = vi.fn();
    render(<DetailToolbar modelName="item" data={{ id: 9 }} isEditing={false} onWorkflowComplete={done} />);
    fireEvent.click(screen.getByText('list'));
    await waitFor(() => expect(done).toHaveBeenCalledTimes(1));
    expect(manageAction).toHaveBeenCalledWith('inventory_adjustment_list', { ids: [9], with_bom: false });
    expect(done.mock.calls[0][0].message).toBe('Downloaded adjust.csv: 1 item');
    ask.mockRestore();
  });
});

describe('DetailToolbar delete on a record\'s own page', () => {
  const cancel = () => screen.queryByTitle(/^Cancel \/ Close Record/);
  const held = () => screen.queryByTitle('Delete Record (release ⌘ for Cancel)');
  const hold = () => fireEvent.keyDown(window, { key: 'Meta', metaKey: true });

  it('holding ⌘ turns Cancel into Delete, which asks twice and then deletes', () => {
    const ask = vi.spyOn(window, 'confirm').mockReturnValue(true);
    const [onDelete, onClose] = [vi.fn(), vi.fn()];
    render(<DetailToolbar modelName="invoice" data={{ id: 5, ida: '1005' }} isEditing={false} canEdit={false} onClose={onClose} onDelete={onDelete} />);
    expect(cancel()!.getAttribute('title')).toBe('Cancel / Close Record (hold ⌘ to delete)');
    hold();
    fireEvent.click(held()!);
    expect(ask.mock.calls.map(([q]) => q)).toEqual(['Delete invoice 1005?', 'CONFIRM: Permanently delete invoice 1005. This cannot be undone.']);
    expect(onDelete).toHaveBeenCalledTimes(1);
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.keyUp(window, { key: 'Meta', metaKey: false });
    expect(held()).toBeNull();
    ask.mockRestore();
  });

  it('a no to either question deletes nothing', () => {
    const onDelete = vi.fn();
    render(<DetailToolbar modelName="invoice" data={{ id: 5, ida: '1005' }} isEditing={false} onClose={vi.fn()} onDelete={onDelete} />);
    const ask = vi.spyOn(window, 'confirm').mockReturnValueOnce(true).mockReturnValueOnce(false);
    fireEvent.click(screen.getByTitle('Delete Record'));
    expect(ask).toHaveBeenCalledTimes(2);
    ask.mockReset().mockReturnValue(false);
    fireEvent.click(screen.getByTitle('Delete Record'));
    expect(ask).toHaveBeenCalledTimes(1);
    expect(onDelete).not.toHaveBeenCalled();
    ask.mockRestore();
  });

  it('promises no delete to a person who is handed none', () => {
    render(<DetailToolbar modelName="invoice" data={{ id: 5 }} isEditing={false} onClose={vi.fn()} />);
    expect(cancel()!.getAttribute('title')).toBe('Cancel / Close Record');
    hold();
    expect(held()).toBeNull();
    expect(screen.queryByTitle('Delete Record')).toBeNull();
    cleanup();
    render(<DetailToolbar modelName="invoice" data={{ id: 5 }} isEditing={false} canDelete={false} onClose={vi.fn()} onDelete={vi.fn()} />);
    expect(cancel()!.getAttribute('title')).toBe('Cancel / Close Record');
    expect(screen.queryByTitle('Delete Record')).toBeNull();
  });
});
