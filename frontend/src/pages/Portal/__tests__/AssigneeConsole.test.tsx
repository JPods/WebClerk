import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';

const data: Record<string, any[]> = {};
const getRecords = vi.fn((model: string, ..._rest: any[]) => Promise.resolve({ results: data[model] || [] }));
vi.mock('../../../api/wcapi', () => ({
  getRecords: (m: string, ...a: any[]) => getRecords(m, ...a),
  refusedFrom: (e: any, fallback: string) => ({ message: e?.response?.data?.message || e?.message || fallback }),
}));
const post = vi.fn();
vi.mock('@/api/axios', () => ({ default: { post: (...a: any[]) => post(...a) } }));

import AssigneeConsole from '../AssigneeConsole';

beforeEach(() => {
  for (const k of Object.keys(data)) delete data[k];
  getRecords.mockClear(); post.mockReset();
});

describe('AssigneeConsole', () => {
  it('shows their units and opens a claim with their words', async () => {
    data.serial = [{ id: 7, serial_ida: 'SN-500', item_ida: 'PUMP-2', status: 'issued' }];
    post.mockResolvedValue({ data: { data: { result: { claim_id: 31 } } } });
    render(<AssigneeConsole />);
    fireEvent.click(await screen.findByText('Make a claim'));
    fireEvent.change(screen.getByLabelText('What is wrong'), { target: { value: 'It leaks.' } });
    fireEvent.click(screen.getByText('Open claim'));
    await waitFor(() => expect(post).toHaveBeenCalledWith('/wcapi/serial/7/claim/', { notes: 'It leaks.' }));
    expect(await screen.findByText(/Claim opened/)).toBeTruthy();
  });

  it('shows a claim’s public record and adds to it', async () => {
    data.action = [{ id: 31, action: { en: 'Warranty claim: SN-500' }, status: 'open',
      comments: { public: [{ user: 'Olive Owner', mgs: 'Claim opened. It leaks.', time: 'Dec 1' }] } }];
    post.mockResolvedValue({ data: { data: { result: { count: 2 } } } });
    render(<AssigneeConsole />);
    fireEvent.click(await screen.findByText('Open'));
    expect(screen.getByText('Claim opened. It leaks.')).toBeTruthy();
    fireEvent.change(screen.getByLabelText('Add a comment'), { target: { value: 'Still leaking.' } });
    fireEvent.click(screen.getByText('Add comment'));
    await waitFor(() => expect(post).toHaveBeenCalledWith('/wcapi/action/31/comment/', { text: 'Still leaking.' }));
  });

  it('shows a refusal as the server words it', async () => {
    data.serial = [{ id: 7, serial_ida: 'SN-500', status: 'warranty' }];
    post.mockRejectedValue({ response: { data: { message: 'Action 31 is already open on unit SN-500.' } } });
    render(<AssigneeConsole />);
    fireEvent.click(await screen.findByText('Make a claim'));
    fireEvent.change(screen.getByLabelText('What is wrong'), { target: { value: 'Again.' } });
    fireEvent.click(screen.getByText('Open claim'));
    expect(await screen.findByText('Action 31 is already open on unit SN-500.')).toBeTruthy();
  });
});
