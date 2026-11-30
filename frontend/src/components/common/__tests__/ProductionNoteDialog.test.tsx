import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import ProductionNoteDialog, { noteText } from '../ProductionNoteDialog';

describe('Add Production Note (2026-11-30)', () => {
  it('sends the trimmed text and nothing when empty', () => {
    expect(noteText('   ')).toBeNull();
    const onAdd = vi.fn();
    render(<ProductionNoteDialog onCancel={() => {}} onAdd={onAdd} />);
    const add = screen.getByText('Add') as HTMLButtonElement;
    expect(add.disabled).toBe(true);
    fireEvent.change(screen.getByPlaceholderText(/What was done/), { target: { value: '  QC passed  ' } });
    fireEvent.click(screen.getByText('Add'));
    expect(onAdd).toHaveBeenCalledWith('QC passed');
  });
});
