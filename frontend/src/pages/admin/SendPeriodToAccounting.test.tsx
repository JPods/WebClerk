import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const get = vi.fn();
const manageAction = vi.fn();
vi.mock('@/api/axios', () => ({ default: { get: (...a: unknown[]) => get(...a) } }));
vi.mock('@/api/wcapi', async (real) => ({ ...(await real() as object), manageAction: (...a: unknown[]) => manageAction(...a) }));
import SendPeriodToAccounting, { fileNameOf, nextToSend, type SentClose } from './SendPeriodToAccounting';

const some = { entries: 4, total_debits: 20, total_credits: 20 };
const none = { entries: 0, total_debits: 0, total_credits: 0 };
const sent = { id: 90, dt_created: 1, start_date: null, end_date: '2026-11-08', division: '', ...some, sent_by: 'ann@example.com',
  downloads: [{ by: 'ann@example.com', dt: 1, format: 'generic_csv' }] };
const close = (id: number, more: object = {}): SentClose => ({ id, status: 'active', start_date: null, end_date: `2026-11-${id}`,
  sends: [], unsent: some, reconciled: null, ...more });
const onChanged = vi.fn(() => Promise.resolve());
const show = (closes: SentClose[], maySend = true) => render(
  <SendPeriodToAccounting closes={closes} maySend={maySend} dayLabel={(d) => d ?? ''} onChanged={onChanged} />);

// jsdom's Blob has no text(); every browser's does.
Blob.prototype.text ??= function text(this: Blob) {
  return new Promise<string>((done) => { const r = new FileReader(); r.onload = () => done(String(r.result)); r.readAsText(this); });
};

describe('SendPeriodToAccounting', () => {
  beforeEach(() => {
    manageAction.mockReset(); get.mockReset(); onChanged.mockClear();
    get.mockImplementation((_url: string, options?: { params: object }) => (options ? Promise.resolve({ data: new Blob(['x']), headers: {} })
      : Promise.resolve({ data: { data: { available: ['GL Export — Generic CSV'] } } })));
    window.URL.createObjectURL = vi.fn(() => 'blob:x'); window.URL.revokeObjectURL = vi.fn();
  });

  it('offers the oldest close with something to send, else the latest', () => {
    expect(nextToSend([close(22), close(15), close(8, { unsent: none })])?.id).toBe(15);
    expect(nextToSend([close(22, { unsent: none }), close(15, { unsent: none })])?.id).toBe(22);
    expect(nextToSend([close(22, { status: 'reopened', unsent: null })])).toBeUndefined();
  });

  it('keeps the file name the server gave', () => {
    expect(fileNameOf('attachment; filename="start_2026-11-08_gl_journal.csv"')).toBe('start_2026-11-08_gl_journal.csv');
    expect(fileNameOf(undefined)).toBe('gl_journal');
  });

  it('sends a period, then downloads that send', async () => {
    manageAction.mockResolvedValue({ id: 91 });
    show([close(15)]);
    const button = await screen.findByRole('button', { name: 'Send and download' }) as HTMLButtonElement;
    await waitFor(() => expect(button.disabled).toBe(false));
    fireEvent.click(button);
    await waitFor(() => expect(get).toHaveBeenCalledWith('/wcapi/reports/gl-export/',
      { params: { report: 'GL Export — Generic CSV', send: 91 }, responseType: 'blob' }));
    expect(manageAction).toHaveBeenCalledWith('send_period', { close_id: 15 });
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
  });

  it('does not send a sent period again: it offers the same file', async () => {
    show([close(15, { sends: [sent], unsent: none })]);
    expect(screen.getByText('Every entry of this period was sent.')).toBeTruthy();
    expect((screen.getByRole('button', { name: 'Send the rest' }) as HTMLButtonElement).disabled).toBe(true);
    const again = screen.getByRole('button', { name: 'Download again' }) as HTMLButtonElement;
    await waitFor(() => expect(again.disabled).toBe(false));
    fireEvent.click(again);
    await waitFor(() => expect(get).toHaveBeenCalledWith(expect.anything(), expect.objectContaining({ params: expect.objectContaining({ send: 90 }) })));
    expect(manageAction).not.toHaveBeenCalled();
  });

  it('says a refusal in the server\'s words, from a file request too', async () => {
    get.mockImplementation((_url: string, options?: object) => (options
      ? Promise.reject({ response: { status: 404, data: new Blob([JSON.stringify({ message: 'No such send.' })]) } })
      : Promise.resolve({ data: { data: { available: ['GL Export — Generic CSV'] } } })));
    show([close(15, { sends: [sent], unsent: none })]);
    const again = screen.getByRole('button', { name: 'Download again' }) as HTMLButtonElement;
    await waitFor(() => expect(again.disabled).toBe(false));
    fireEvent.click(again);
    expect((await screen.findByRole('alert')).textContent).toBe('No such send.');
  });

  it('shows what was sent, and no buttons, to someone who may not send', () => {
    show([close(15, { sends: [sent] })], false);
    expect(screen.getByText(/Sent .* by ann@example.com/)).toBeTruthy();
    expect(screen.queryAllByRole('button')).toHaveLength(0);
  });
});
