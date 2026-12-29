import { beforeEach, describe, expect, it, vi } from 'vitest';

const manageAction = vi.fn();
vi.mock('@/api/wcapi', () => ({ manageAction: (...a: unknown[]) => manageAction(...a) }));
import { answerText, emailDocuments, question } from './emailDocuments';

const row = (id: number) => ({ id, ida: `${id}-inv` });

describe('emailing the selected documents', () => {
  beforeEach(() => { manageAction.mockReset(); });

  it('asks with the count', () => {
    expect(question('invoice', 12)).toBe('Email 12 invoices to their contacts now?');
    expect(question('quote', 1)).toBe('Email 1 quote to its contact now?');
  });

  it('sends a long selection in parts and adds the answers', async () => {
    manageAction.mockImplementation(async (_a, { ids }) => ({
      sent: ids.filter((id: number) => id !== 3).map(row),
      refused: ids.filter((id: number) => id === 3).map((id: number) => ({ ...row(id), message: 'Invoice 3-inv was not emailed: it was canceled.' })) }));
    const answer = await emailDocuments('invoice', Array.from({ length: 23 }, (_, n) => n + 1));
    expect(manageAction.mock.calls.map(([, p]) => p.ids.length)).toEqual([10, 10, 3]);
    expect(answerText('invoice', answer)).toBe('22 invoices emailed.\n1 not emailed:\nInvoice 3-inv was not emailed: it was canceled.');
  });

  it('stops when a part fails, and says what is not known', async () => {
    manageAction.mockResolvedValueOnce({ sent: [row(1)], refused: [] }).mockRejectedValueOnce(new Error('timeout'));
    const answer = await emailDocuments('invoice', Array.from({ length: 25 }, (_, n) => n + 1));
    expect(manageAction).toHaveBeenCalledTimes(2);
    expect(answer.stopped).toContain('up to 10 may have been emailed');
    manageAction.mockReset().mockRejectedValueOnce({ response: { status: 403, data: { message: 'It is for employees.' } } });
    expect((await emailDocuments('invoice', [1, 2])).stopped).toBe('Stopped: It is for employees. 2 not emailed.');
  });
});
