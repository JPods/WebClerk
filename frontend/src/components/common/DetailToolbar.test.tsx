import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('react-redux', () => ({ useDispatch: () => vi.fn() }));
vi.mock('@/store/slices/toastSlice', () => ({ showToast: (x: unknown) => x }));
vi.mock('@/context/FormattingContext', () => ({ useFormatting: () => ({}) }));
vi.mock('@/components/print/UniversalPrint', () => ({ openUniversalPrint: vi.fn() }));
vi.mock('@/apps/transactions/components/detail/TransactionPrint', () => ({ openPrintWindow: vi.fn() }));
vi.mock('./PrintReportDropdown', () => ({ default: () => null }));
vi.mock('./WorkflowSelect', () => ({ WorkflowSelect: () => null }));
vi.mock('@/api/wcapi', () => ({ manageAction: vi.fn(), getRecords: () => Promise.resolve({ results: [] }) }));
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
