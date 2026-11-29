import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';

const manageAction = vi.fn();
vi.mock('../../../api/wcapi', () => ({
  manageAction: (...a: any[]) => manageAction(...a),
  refusedFrom: (e: any, fallback: string) => ({ message: e?.message || fallback }),
}));
const del = vi.fn();
vi.mock('@/api/axios', () => ({ apiClient: { delete: (...a: any[]) => del(...a) } }));
vi.mock('../../../components/common/DataGrid', () => ({
  default: (p: any) => (
    <table><tbody>{(p.records || []).map((r: any) => (
      <tr key={r.id}>{p.richColumns.map((c: any) => <td key={c.name}>{c.cell ? c.cell(r) : r[c.name]}</td>)}</tr>
    ))}</tbody></table>
  ),
}));

import HeldDocuments from '../HeldDocuments';

beforeEach(() => { manageAction.mockReset(); del.mockReset(); });

describe('HeldDocuments', () => {
  it('lists held documents with why, offers Delete and no Clear', async () => {
    manageAction.mockResolvedValue({ data: { results: [
      { id: 3, name: 'broken.png', parent: { model: 'invoice', id: 9 }, review_state: 'waiting_for_review', why: "Waiting for Athena's review." },
    ] } });
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    del.mockResolvedValue({});
    render(<HeldDocuments />);
    expect(await screen.findByText("Waiting for Athena's review.")).toBeTruthy();
    expect(screen.getByText('Waiting for review')).toBeTruthy();
    expect(screen.queryByRole('button', { name: /clear/i })).toBeNull();
    fireEvent.click(screen.getByLabelText('Delete broken.png'));
    await waitFor(() => expect(del).toHaveBeenCalledWith('/wcapi/document/3/delete/'));
  });
});
