import { beforeEach, describe, expect, it, vi } from 'vitest';

const gone = vi.hoisted(() => vi.fn());
vi.mock('@/api/wcapi', () => ({ deleteRecord: gone }));
vi.mock('@/hooks/useRecordForm', () => ({ refusalMessage: (e: any) => e?.response?.data?.message || String(e) }));
import { deleteFromPage } from './deleteFromPage';

describe('a delete from a record\'s own page', () => {
  beforeEach(() => { gone.mockReset(); });
  it('says the record is deleted', async () => {
    gone.mockResolvedValue({});
    const tell = vi.fn();
    expect(await deleteFromPage('invoice', 200, 'invoice 1200', tell)).toBe(true);
    expect(gone).toHaveBeenCalledWith('invoice', 200);
    expect(tell).toHaveBeenCalledWith({ message: 'invoice 1200 deleted', type: 'success' });
  });
  it('shows the server\'s refusal whole and reports the record still there', async () => {
    const words = 'Not deleted. Invoice 1180 is journalized, so it is reversed, not ended. To reverse it: make a credit memo.';
    gone.mockRejectedValue({ response: { status: 409, data: { message: words } } });
    const tell = vi.fn();
    expect(await deleteFromPage('invoice', 180, 'invoice 1180', tell)).toBe(false);
    expect(tell).toHaveBeenCalledWith({ message: `invoice 1180 was not deleted: ${words}`, type: 'error', duration: 10000 });
  });
});
