import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const manageAction = vi.fn();
vi.mock('@/api/wcapi', () => ({ manageAction: (...a: unknown[]) => manageAction(...a) }));
import { isReversalReport, question, runReversalReport } from './reversalReports';

const rows = [{ id: 4, ida: 'BIKE' }, { id: 9, ida: 'HUB' }];

describe('the reports that make negative workorders', () => {
  beforeEach(() => { manageAction.mockReset(); manageAction.mockResolvedValue({ made: [{ message: 'BIKE: made' }], refused: [{ message: 'HUB: no bill' }] }); });
  afterEach(() => vi.restoreAllMocks());

  it('says how many and asks for the quantity', async () => {
    const asked = vi.spyOn(window, 'prompt').mockReturnValue(' 3, 2 ');
    expect(await runReversalReport('return_to_bom', rows)).toBe('1 made and left open.\nBIKE: made\n1 not made:\nHUB: no bill');
    expect(asked.mock.calls[0][0]).toContain('Make 2 open negative workorders');
    expect(asked.mock.calls[0][0]).toContain('BIKE, HUB');
    expect(manageAction).toHaveBeenCalledWith('return_to_bom', { ids: [4, 9], quantity: '3, 2' });
    expect(question('return_to_bom', rows.slice(0, 1))).toContain('A number.');
  });

  it('makes nothing without a quantity, or when the person does not go on', async () => {
    vi.spyOn(window, 'prompt').mockReturnValue('  ');
    vi.spyOn(window, 'confirm').mockReturnValue(false);
    expect(await runReversalReport('return_to_bom', rows)).toBe('');
    expect(await runReversalReport('reverse_workorder', rows)).toBe('');
    expect(manageAction).not.toHaveBeenCalled();
  });

  it('says when it is not known what was made', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    manageAction.mockRejectedValueOnce(new Error('timeout'));
    expect(await runReversalReport('reverse_workorder', rows)).toContain('Look at the workorders before running it again');
    manageAction.mockRejectedValueOnce({ response: { status: 403, data: { message: 'It is for employees.' } } });
    expect(await runReversalReport('reverse_workorder', rows)).toBe('Nothing was made: It is for employees.');
    expect(isReversalReport('email_documents')).toBe(false);
  });
});
