/** A pick list shows labels and stores values (Bill, 2026-12-20, Q437). */
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { SelectWidget } from './SelectWidget';
import FieldRow from '@/apps/transactions/components/detail/FieldRow';

const options = [{ value: 'refund', label: 'Refund against a credit memo' }, { value: 'refund-expense', label: 'Refund, nothing returned' }];
const shown = () => { const s = screen.getByRole('combobox') as HTMLSelectElement; return s.options[s.selectedIndex].text; };

describe('SelectWidget', () => {
  it('shows the label and gives back the stored value', () => {
    const onChange = vi.fn();
    render(<SelectWidget name="category" value="refund" onChange={onChange} options={options} />);
    expect(shown()).toBe('Refund against a credit memo');
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'refund-expense' } });
    expect(onChange).toHaveBeenCalledWith('refund-expense');
  });
  it('shows a value the list does not have, as stored', () => {
    render(<SelectWidget name="category" value="old-kind" onChange={vi.fn()} options={options} />);
    expect(shown()).toBe('old-kind');
  });
  it('shows the label read-only and in print', () => {
    const { unmount } = render(<SelectWidget name="category" value="refund" onChange={vi.fn()} options={options} disabled />);
    expect(shown()).toBe('Refund against a credit memo');
    unmount();
    render(<SelectWidget name="category" value="refund" onChange={vi.fn()} options={options} mode="print" />);
    expect(screen.getByText('Refund against a credit memo')).toBeTruthy();
  });
});

describe('FieldRow', () => {
  const row = (more: object) => render(<FieldRow field="category" label="category" data={{ category: 'refund-expense' }}
    isEditing={false} options={options} onChange={vi.fn()} {...more} />);
  it('shows the label on a form, viewing and editing', () => {
    const { unmount } = row({ fieldType: 'select' });
    expect(shown()).toBe('Refund, nothing returned');
    unmount();
    row({ fieldType: 'select', isEditing: true });
    expect(shown()).toBe('Refund, nothing returned');
  });
  it('shows the label on a field the layout makes read-only', () => {
    row({ fieldType: 'readonly' });
    expect(screen.getByText('Refund, nothing returned')).toBeTruthy();
  });
});
