import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';

const getRecords = vi.fn();
vi.mock('../../../api/wcapi', () => ({
  getRecords: (...a: any[]) => getRecords(...a),
  refusedFrom: (e: any, fallback: string) => ({ message: e?.message || fallback }),
}));
const post = vi.fn();
vi.mock('@/api/axios', () => ({ apiClient: { post: (...a: any[]) => post(...a), get: vi.fn() } }));

import RecordFiles from '../RecordFiles';

beforeEach(() => { getRecords.mockReset(); post.mockReset(); });

describe('RecordFiles', () => {
  it("lists the record's files and asks only for that record's", async () => {
    getRecords.mockResolvedValue({ results: [{ id: 7, name: 'broken.png', size_bytes: 2048 }] });
    render(<RecordFiles model="invoice" recordId={12} />);
    expect(await screen.findByText('broken.png')).toBeTruthy();
    expect(getRecords).toHaveBeenCalledWith('document', expect.objectContaining({ target_model: 'invoice', record_id: 12 }));
  });

  it('uploads to the record and shows the server refusal as worded', async () => {
    getRecords.mockResolvedValue({ results: [] });
    post.mockRejectedValue({ response: { status: 413, data: { detail: 'Files may be up to 10 MB; this one is 12.0 MB.' } } });
    render(<RecordFiles model="action" recordId={3} />);
    const input = await screen.findByLabelText('Add a photo or PDF');
    fireEvent.change(input, { target: { files: [new File(['x'], 'big.png', { type: 'image/png' })] } });
    expect(await screen.findByText('Files may be up to 10 MB; this one is 12.0 MB.')).toBeTruthy();
    const form = post.mock.calls[0][1] as FormData;
    expect(post.mock.calls[0][0]).toBe('/wcapi/upload/');
    expect(form.get('target_model')).toBe('action');
    expect(form.get('parent_id')).toBe('3');
  });

  it('says the file is checked once it is uploaded', async () => {
    getRecords.mockResolvedValue({ results: [] });
    post.mockResolvedValue({ data: { document_id: 9 } });
    render(<RecordFiles model="order" recordId={4} />);
    fireEvent.change(await screen.findByLabelText('Add a photo or PDF'),
                     { target: { files: [new File(['x'], 'photo.jpg', { type: 'image/jpeg' })] } });
    await waitFor(() => expect(screen.getByText(/photo.jpg uploaded/)).toBeTruthy());
  });
});
