import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('react-redux', () => ({ useDispatch: () => vi.fn() }));
vi.mock('@/store/slices/toastSlice', () => ({ showToast: (x: unknown) => x }));
vi.mock('@/context/FormattingContext', () => ({ useFormatting: () => ({}) }));
vi.mock('@/components/print/UniversalPrint', () => ({ openUniversalPrint: vi.fn() }));
vi.mock('@/apps/transactions/components/detail/TransactionPrint', () => ({ openPrintWindow: vi.fn() }));
vi.mock('./PrintReportDropdown', () => ({ default: ({ onSelect }: any) => (
  <><button onClick={() => onSelect({ name: 'Email Invoice', config: { action: 'email_documents', params: { model: 'invoice' }, params_from_record: { ids: 'id' } } })}>email</button>
    <button onClick={() => onSelect({ name: 'Return', config: { action: 'return_to_bom', ask: { quantity: 'How many go back?' }, params_from_record: { ids: 'id' } } })}>return</button></>) }));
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

describe('DetailToolbar after a report that acts on the record', () => {
  it('reads the record again, for the line that says it was emailed, and never over unsaved edits', async () => {
    vi.mocked(manageAction).mockResolvedValue({ message: 'Invoice 5 emailed' } as any);
    const [refresh, done] = [vi.fn(), vi.fn()];
    const show = (isEditing: boolean) => render(<DetailToolbar modelName="invoice" data={{ id: 5 }} isEditing={isEditing}
      onWorkflowRefresh={refresh} onWorkflowComplete={done} />);
    show(false);
    fireEvent.click(screen.getByText('email'));
    await waitFor(() => expect(refresh).toHaveBeenCalledTimes(1));
    expect(manageAction).toHaveBeenCalledWith('email_documents', { model: 'invoice', ids: 5 });
    cleanup();
    show(true);
    fireEvent.click(screen.getByText('email'));
    await waitFor(() => expect(done).toHaveBeenCalledTimes(2));
    expect(refresh).toHaveBeenCalledTimes(1);
  });
  it('asks what only the person knows, and runs nothing without an answer', async () => {
    vi.mocked(manageAction).mockReset().mockResolvedValue({ message: 'made' } as any);
    render(<DetailToolbar modelName="item" data={{ id: 8 }} isEditing={false} />);
    const asked = vi.spyOn(window, 'prompt').mockReturnValueOnce(null).mockReturnValueOnce(' 3 ');
    fireEvent.click(screen.getByText('return'));
    fireEvent.click(screen.getByText('return'));
    await waitFor(() => expect(manageAction).toHaveBeenCalledTimes(1));
    expect(asked).toHaveBeenCalledWith('How many go back?');
    expect(manageAction).toHaveBeenCalledWith('return_to_bom', { ids: 8, quantity: '3' });
  });
});
