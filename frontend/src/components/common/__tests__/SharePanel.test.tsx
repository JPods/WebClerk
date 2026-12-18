import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const post = vi.fn();
vi.mock('@/api/axios', () => ({ apiClient: { post: (...a: any[]) => post(...a) } }));
vi.mock('@/api/wcapi', () => ({ refusedFrom: (e: any, fallback: string) => ({ message: e?.message || fallback }) }));
vi.mock('@/components/common/DataGrid', () => ({
  default: (p: any) => (
    <table><tbody>{p.records.map((r: any) => (
      <tr key={r.id}>{p.richColumns.map((c: any) => <td key={c.name}>{c.cell ? c.cell(r) : r[c.name]}</td>)}</tr>
    ))}</tbody></table>
  ),
}));

import SharePanel from '../SharePanel';

const row = (over: object) => ({ id: 4, for: 'Ana', why: 'Tender', state: 'active', made_by: 'Bill', dt_expires: 1800000000000, openings: 2, max_openings: 5, dt_last_opened: 0, ...over });
const answer = (result: any) => ({ data: { data: { result } } });
const ends = { first: '2026-12-18', default: '2027-01-01', last: '2027-03-18' };
let list: any;

beforeEach(() => {
  list = { links: [row({}), row({ id: 5, for: 'Ben', state: 'cancelled', max_openings: null })], held: '', ends };
  post.mockReset();
  post.mockImplementation((url: string) => Promise.resolve(answer(
    url.endsWith('/shares/') ? list : url.endsWith('/share/') ? { address: 'https://x.example/wcapi/_shared/#tok', note: '' } : {})));
});

describe('SharePanel', () => {
  it('makes a link with the server\'s default day and shows it to copy', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    render(<SharePanel documentId={7} />);
    await waitFor(() => expect((screen.getByLabelText('last day') as HTMLInputElement).value).toBe('2027-01-01'));
    expect((screen.getByLabelText('last day') as HTMLInputElement).max).toBe('2027-03-18');
    fireEvent.change(screen.getByLabelText('for'), { target: { value: 'ana@city.example' } });
    fireEvent.change(screen.getByLabelText('why'), { target: { value: 'Tender 12' } });
    fireEvent.click(screen.getByText('Make link'));
    expect(((await screen.findByLabelText('private link')) as HTMLInputElement).value).toBe('https://x.example/wcapi/_shared/#tok');
    expect(post).toHaveBeenCalledWith('/wcapi/document/7/share/', { for: 'ana@city.example', why: 'Tender 12', ends: '2027-01-01', max_openings: '' });
    fireEvent.click(screen.getByText('Copy link'));
    expect(await screen.findByText('Copied')).toBeTruthy();
    expect(writeText).toHaveBeenCalledWith('https://x.example/wcapi/_shared/#tok');
  });

  it('lists state and openings, and cancels only an open link', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    render(<SharePanel documentId={7} />);
    expect(await screen.findByText('2 of 5')).toBeTruthy();
    expect(screen.getByText('Cancelled')).toBeTruthy();
    expect(screen.queryByLabelText('Cancel the link for Ben')).toBeNull();
    fireEvent.click(screen.getByLabelText('Cancel the link for Ana'));
    await waitFor(() => expect(post).toHaveBeenCalledWith('/wcapi/document/7/unshare/', { link_id: 4 }));
  });

  it('offers no form for a held document, and says why', async () => {
    list = { ...list, held: 'The file was received and is waiting for review.' };
    render(<SharePanel documentId={7} />);
    expect(await screen.findByTestId('share-held')).toBeTruthy();
    expect(screen.queryByText('Make link')).toBeNull();
  });

  it('shows the server\'s refusal', async () => {
    post.mockRejectedValue(new Error('A private link is made and cancelled by a person, not by an agent.'));
    render(<SharePanel documentId={7} />);
    expect(await screen.findByRole('alert')).toBeTruthy();
  });
});
