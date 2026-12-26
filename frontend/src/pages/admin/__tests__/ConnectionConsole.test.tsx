import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';

const manageAction = vi.fn();
vi.mock('../../../api/wcapi', () => ({
  manageAction: (...a: any[]) => manageAction(...a),
  refusedFrom: (e: any, fallback: string) => ({ message: e?.message || fallback }),
}));
const post = vi.fn();
vi.mock('@/api/axios', () => ({ apiClient: { post: (...a: any[]) => post(...a) } }));
vi.mock('../../../components/common/DataGrid', () => ({
  default: (p: any) => (
    <table><tbody>{(p.records || []).map((r: any) => (
      <tr key={r.id}>{p.richColumns.map((c: any) => <td key={c.name}>{c.cell ? c.cell(r) : r[c.name]}</td>)}</tr>
    ))}</tbody></table>
  ),
}));

import ConnectionConsole from '../ConnectionConsole';

const rows = [
  { id: 1, direction: 'push', partner: { id: 3, name: 'Acme Supply' }, record: { model: 'purchase', purchase_ida: 'PO-41' },
    status: 'error', dt_created: 1, acted_by: { id: 9, name: 'Ann', verb: 'sent' }, error: 'Connection refused', bundle_uuid: 'u1' },
  { id: 2, direction: 'pull', partner: { id: 3, name: 'Acme Supply' }, record: { model: 'order', order_id: 7, order_ida: 'SO-7' },
    status: 'pending', dt_created: 2, acted_by: null, approved: false, error: '', bundle_uuid: 'u2' },
];
const page = (admin: boolean) => ({ data: { results: rows, total: 2, directions: ['pull', 'push'], statuses: ['error', 'pending'],
  may_send: admin, may_approve: admin, ...(admin ? { connections: [{ id: 3, name: 'Acme Supply' }] } : {}) } });

beforeEach(() => { manageAction.mockReset(); post.mockReset(); });

describe('ConnectionConsole', () => {
  it('shows both directions, the partner, the record, who acted and the error, read-only for an employee', async () => {
    manageAction.mockResolvedValue(page(false));
    render(<ConnectionConsole />);
    expect(await screen.findByText('Connection refused')).toBeTruthy();
    const cells = Array.from(document.querySelectorAll('td')).map((td) => td.textContent);
    expect(cells).toContain('outbound');
    expect(cells).toContain('inbound');
    expect(screen.getByText('purchase PO-41')).toBeTruthy();
    expect(screen.getByText('Ann (sent)')).toBeTruthy();
    expect(screen.queryByText('Approve')).toBeNull();
    expect(screen.queryByText('Send a purchase to a vendor')).toBeNull();
  });

  it('filters by direction and status through the server', async () => {
    manageAction.mockResolvedValue(page(false));
    render(<ConnectionConsole />);
    await screen.findByText('Connection refused');
    fireEvent.change(screen.getByLabelText('direction'), { target: { value: 'pull' } });
    await waitFor(() => expect(manageAction).toHaveBeenLastCalledWith('get_connection_console',
      expect.objectContaining({ direction: 'pull' })));
    fireEvent.change(screen.getByLabelText('status'), { target: { value: 'error' } });
    await waitFor(() => expect(manageAction).toHaveBeenLastCalledWith('get_connection_console',
      expect.objectContaining({ direction: 'pull', status: 'error' })));
  });

  it('gives admin Approve on a received order and the send form', async () => {
    manageAction.mockResolvedValue(page(true));
    post.mockResolvedValue({ data: {} });
    render(<ConnectionConsole />);
    fireEvent.click(await screen.findByLabelText('Approve SO-7'));
    await waitFor(() => expect(post).toHaveBeenCalledWith('/wcapi/sync/bundle/u2/approve/', { bundle_id: 2 }));
    expect(screen.getByText('Send a purchase to a vendor')).toBeTruthy();
  });

  it('shows a received bundle as waiting and imports it when admin says so', async () => {
    const waiting = { ...rows[1], id: 5, status: '', record: { model: 'po_to_so' }, waiting: true };
    manageAction.mockResolvedValue({ data: { ...page(true).data, results: [waiting] } });
    post.mockResolvedValue({ data: { data: { result: { order_id: 9, order_ida: 'SO-9' } } } });
    render(<ConnectionConsole />);
    expect(await screen.findByText('waiting for import')).toBeTruthy();
    fireEvent.click(screen.getByLabelText('Import bundle 5'));
    await waitFor(() => expect(post).toHaveBeenCalledWith('/wcapi/bundle/5/import/', {}));
    expect(await screen.findByText(/Order SO-9 made, planned/)).toBeTruthy();
  });
});
