/**
 * ContactSelectWidget — any contact may be assigned (Bill, 2026-11-28). The label's list offers
 * staff; the search box finds a contact of any organization and adds it to the roster.
 */
import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';

const getRecords = vi.fn();
vi.mock('../../api/wcapi', () => ({ getRecords: (...a: any[]) => getRecords(...a) }));
let user: any = { id: 3, is_portal: false, role: 'sales' };
vi.mock('@/store/hooks', () => ({ useAppSelector: (f: any) => f({ auth: { user } }) }));

import { ContactSelectWidget, contactAttention } from './ContactSelectWidget';

const staff = { id: 8, ida: '8', attention: 'Bill James', is_staff: true };
const outside = { id: 11045, ida: '11045', attention: 'Jordan placeholder contact', company: 'Jordan' };

beforeEach(() => {
  user = { id: 3, is_portal: false, role: 'sales' };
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
  it('takes a contact\'s attention, then first and last name, then id', () => {
    expect(contactAttention({ id: 1, attention: 'A B' })).toBe('A B');
    expect(contactAttention({ id: 1, name_first: 'A', name_last: 'B' })).toBe('A B');
    expect(contactAttention({ id: 7 })).toBe('Contact #7');
  });

  it('finds a contact who is not staff and adds it to the roster', async () => {
    const onChange = vi.fn();
    render(<ContactSelectWidget name="assigned_to" value={[{ id: 8, ida: '8', attention: 'Bill James', org_id: null, email: '', role: 'admin' }]} onChange={onChange} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });

    await search('jor');
    expect(getRecords).toHaveBeenCalledWith('contact', { keyword: 'jor', is_active: true, limit: 20 });
    fireEvent.click(screen.getByRole('button', { name: /Jordan placeholder contact/ }));

    expect(onChange).toHaveBeenCalledWith([
      { id: 8, ida: '8', attention: 'Bill James' },
      { id: 11045, ida: '11045', attention: 'Jordan placeholder contact' },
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
    render(<ContactSelectWidget name="assigned_to" value={[{ id: 11045, ida: '11045', attention: 'Jordan placeholder contact' }]} onChange={vi.fn()} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });

    await search('jor');
    expect(screen.queryByRole('button', { name: /Jordan placeholder contact/ })).toBeNull();
    expect(screen.getByText('no contact found')).toBeTruthy();
  });

  it('shows a person by attention, with ida and id on the chip', async () => {
    render(<ContactSelectWidget name="assigned_to" value={[{ id: 11045, ida: 'JO-1', attention: 'Jordan placeholder contact' }]} onChange={vi.fn()} disabled />);
    const chip = screen.getByText('Jordan placeholder contact');
    expect(chip.getAttribute('title')).toBe('Jordan placeholder contact · ida JO-1 · id 11045');
  });

  it('adds a staff person from the list by attention, with ida and id', async () => {
    const onChange = vi.fn();
    render(<ContactSelectWidget name="assigned_to" value={[]} onChange={onChange} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    fireEvent.change(screen.getByRole('combobox'), { target: { value: '8' } });
    expect(onChange).toHaveBeenCalledWith([{ id: 8, ida: '8', attention: 'Bill James' }]);
  });

  it('offers no search when the field is read only', () => {
    render(<ContactSelectWidget name="assigned_to" value={[]} onChange={vi.fn()} disabled />);
    expect(screen.queryByRole('searchbox')).toBeNull();
  });

  // Defect 34: a vendor reads a card of its Kanban. The staff list is refused a portal login (400), so it is not asked.
  it.each(['vendor', 'manufacturer'])('a %s login is not asked for the staff list', async (role) => {
    user = { id: 9, is_portal: true, role };
    render(<ContactSelectWidget name="prefs.assigned_to" value={[]} onChange={vi.fn()} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(50); });
    expect(getRecords.mock.calls.filter(([model, params]) => model === 'contact' && params?.is_staff)).toEqual([]);
    expect(getRecords.mock.calls.some(([model]) => model === 'project')).toBe(true);
  });

  it('a staff login asks for it as before', async () => {
    render(<ContactSelectWidget name="prefs.assigned_to" value={[]} onChange={vi.fn()} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(50); });
    expect(getRecords.mock.calls.filter(([model, params]) => model === 'contact' && params?.is_staff).length).toBe(1);
  });
});
