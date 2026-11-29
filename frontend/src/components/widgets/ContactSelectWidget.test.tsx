/**
 * ContactSelectWidget — any contact may be assigned (Bill, 2026-11-28). The label's list offers
 * staff; the search box finds a contact of any organization and adds it to the roster.
 */
import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';

const getRecords = vi.fn();
vi.mock('../../api/wcapi', () => ({ getRecords: (...a: any[]) => getRecords(...a) }));

import { ContactSelectWidget, contactName } from './ContactSelectWidget';

const staff = { id: 8, attention: 'Bill James', is_staff: true };
const outside = { id: 11045, attention: 'Jordan placeholder contact', company: 'Jordan' };

beforeEach(() => {
  vi.useFakeTimers();
  getRecords.mockReset();
  getRecords.mockImplementation(async (model: string, params: any) => {
    if (model !== 'contact') return { results: [] };
    if (params.is_staff) return { results: [staff] };
    return { results: params.keyword === 'jor' ? [outside] : [] };
  });
});
afterEach(() => { cleanup(); vi.useRealTimers(); });

const search = async (text: string) => {
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: text } });
  await act(async () => { await vi.advanceTimersByTimeAsync(300); });
};

describe('ContactSelectWidget', () => {
  it('names a contact by attention, then first and last name, then id', () => {
    expect(contactName({ id: 1, attention: 'A B' })).toBe('A B');
    expect(contactName({ id: 1, name_first: 'A', name_last: 'B' })).toBe('A B');
    expect(contactName({ id: 7 })).toBe('Contact #7');
  });

  it('finds a contact who is not staff and adds it to the roster', async () => {
    const onChange = vi.fn();
    render(<ContactSelectWidget name="assigned_to" value={[{ id: 8, name: 'Bill James' }]} onChange={onChange} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });

    await search('jor');
    expect(getRecords).toHaveBeenCalledWith('contact', { keyword: 'jor', is_active: true, limit: 20 });
    fireEvent.click(screen.getByRole('button', { name: /Jordan placeholder contact/ }));

    expect(onChange).toHaveBeenCalledWith([
      { id: 8, name: 'Bill James' },
      { id: 11045, name: 'Jordan placeholder contact' },
    ]);
  });

  it('does not search on one character and says when nobody is found', async () => {
    render(<ContactSelectWidget name="assigned_to" value={[]} onChange={vi.fn()} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });

    await search('j');
    expect(getRecords.mock.calls.filter(([, p]) => p.keyword)).toHaveLength(0);

    await search('zzz');
    expect(screen.getByText('no contact found')).toBeTruthy();
  });

  it('does not offer a contact already on the roster', async () => {
    render(<ContactSelectWidget name="assigned_to" value={[{ id: 11045, name: 'Jordan placeholder contact' }]} onChange={vi.fn()} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });

    await search('jor');
    expect(screen.queryByRole('button', { name: /Jordan placeholder contact/ })).toBeNull();
    expect(screen.getByText('no contact found')).toBeTruthy();
  });

  it('offers no search when the field is read only', () => {
    render(<ContactSelectWidget name="assigned_to" value={[]} onChange={vi.fn()} disabled />);
    expect(screen.queryByRole('searchbox')).toBeNull();
  });
});
