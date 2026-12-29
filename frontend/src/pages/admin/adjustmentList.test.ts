import { beforeEach, expect, it, vi } from 'vitest';

const manageAction = vi.fn();
const downloadText = vi.fn();
vi.mock('@/api/wcapi', () => ({ manageAction: (...a: unknown[]) => manageAction(...a) }));
vi.mock('@/utils/downloadText', () => ({ downloadText: (...a: unknown[]) => downloadText(...a) }));
import { askWithBom, downloadAdjustmentList } from './adjustmentList';

beforeEach(() => { manageAction.mockReset(); downloadText.mockReset(); });

it('asks for the parts: yes, no, asked again, or not at all', () => {
  const ask = vi.spyOn(window, 'prompt').mockImplementation(() => null);
  expect(askWithBom()).toBeNull();
  ask.mockReturnValueOnce('Y');
  expect(askWithBom()).toBe(true);
  ask.mockReturnValueOnce('maybe').mockReturnValueOnce('no');
  expect(askWithBom()).toBe(false);
  expect(ask).toHaveBeenLastCalledWith(expect.stringContaining('Please answer y or n'), 'n');
});

it('downloads what the server wrote and says what is in it', async () => {
  manageAction.mockResolvedValue({ content: 'uuid,ida\n', filename: 'a.csv', items: 1, parts: 3 });
  expect(await downloadAdjustmentList([1, 2], true)).toMatch(/^Downloaded a\.csv: 1 item, 3 parts\. 1 left out/);
  expect(manageAction).toHaveBeenCalledWith('inventory_adjustment_list', { ids: [1, 2], with_bom: true });
  expect(downloadText).toHaveBeenCalledWith('uuid,ida\n', 'a.csv', 'text/csv');
});
