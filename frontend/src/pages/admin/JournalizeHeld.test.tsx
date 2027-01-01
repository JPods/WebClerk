/** The Journalize page says how many documents a status keeps out of the GL, and lists them (Q823). */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

const manageAction = vi.fn();
vi.mock('@/api/wcapi', () => ({ manageAction: (...a: unknown[]) => manageAction(...a) }));
vi.mock('@/components/common/RecordLink', () => ({ default: ({ label }: { label: string }) => <span>{label}</span> }));
vi.mock('@/components/common/ValueLabel', () => ({ default: ({ value }: { value: string }) => <span>{value}</span> }));

import JournalizeReport, { heldLine } from './JournalizeReport';

const HELD = [{ status: 'no-journal', count: 2, message: "2 invoices are not posted, status 'no-journal': set one's status to released." },
              { status: 'void', count: 1, message: "1 invoice is not posted, status 'void'." }];
const row = (id: number, ida: string, status: string, waiting: string) => ({
  id, ida, status, waiting, party: '', total: 10, dt_created: 0,
  preview: waiting ? null : { posted: false, entries: [], debits: 0, credits: 0, balanced: true, note: '' } });
const report = (over = {}) => ({ result: { model: 'invoice', rows: [row(1, '1-inv', '', '')], ready: 1, waiting: 0, total: 1,
  limit: 200, may_post: true, held: HELD, planned: { count: 3, message: '3 planned invoices will be released by posting.' }, ...over } });

beforeEach(() => {
  manageAction.mockReset();
  manageAction.mockImplementation(async (action: string, params: any) => {
    if (action === 'journalize_selected') return { model: 'invoice', posted: [{ id: 1, ida: '1-inv', created: 2 }], refused: [], batch: 'JB-1', held: HELD };
    return params.report_params.held
      ? report({ rows: [row(7, '7-inv', 'no-journal', 'held out of the GL')], ready: 0, waiting: 1, showing_held: 'no-journal' })
      : report();
  });
  vi.stubGlobal('confirm', () => true);
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const open = () => render(
  <MemoryRouter initialEntries={['/journalize/invoice']}>
    <Routes><Route path="/journalize/:model" element={<JournalizeReport />} /></Routes>
  </MemoryRouter>);

describe('documents a status keeps out of the GL', () => {
  it('are counted by status, with what to change', async () => {
    open();
    expect(await screen.findByText(/2 invoices are not posted, status 'no-journal'/)).toBeTruthy();
    expect(screen.getByText(/1 invoice is not posted, status 'void'/)).toBeTruthy();
  });

  it('are not the planned ones: those are said for information, with nothing to list apart', async () => {
    open();
    const said = await screen.findByText('3 planned invoices will be released by posting.');
    expect(said.querySelector('button')).toBeNull();
  });

  it('are listed when asked, with no tick box, and the way back is there', async () => {
    open();
    fireEvent.click(await screen.findByText('List the 2'));
    expect(await screen.findByText('7-inv')).toBeTruthy();
    expect(screen.queryByRole('checkbox')).toBeNull();
    fireEvent.click(screen.getByText('Back to what may post'));
    expect(await screen.findByText('1-inv')).toBeTruthy();
  });

  it('are counted in the answer of a run, for the period on the screen', async () => {
    open();
    fireEvent.click(await screen.findByRole('checkbox'));
    fireEvent.click(screen.getByText('Post 1'));
    expect(await screen.findByText(/1 posted, 0 refused, 3 not posted because of their status \(2 no-journal, 1 void\)\./)).toBeTruthy();
    await waitFor(() => expect(manageAction.mock.calls.some(([a, p]) => a === 'journalize_selected' && p.period)).toBe(true));
  });

  it('say nothing when there are none', () => {
    expect(heldLine([])).toBe('');
    expect(heldLine(undefined)).toBe('');
    expect(heldLine([{ status: 'void', count: 1, message: '' }])).toBe('1 not posted because of its status (1 void)');
  });
});

describe('the choice of model', () => {
  const offers = (journalizes: string[]) => manageAction.mockImplementation(async (_: string, params: any) => {
    const model = params.report_key.replace('journalize_', '');
    return report({ model, journalizes, held: [], rows: model === 'invoice' ? [row(1, '1-inv', '', '')] : [row(9, '9-cash', '', '')] });
  });

  it('offers what the server says this person journalizes, and opens it with nothing of the other left', async () => {
    offers(['invoice', 'cash', 'receipt', 'workorder']);
    open();
    await screen.findByText('1-inv');
    const choice = screen.getByLabelText('What to journalize') as HTMLSelectElement;
    expect([...choice.options].map((o) => o.value)).toEqual(['invoice', 'cash', 'receipt', 'workorder']);
    fireEvent.click(screen.getByText('Tick all ready'));
    fireEvent.change(choice, { target: { value: 'cash' } });
    expect(screen.queryByText('1-inv')).toBeNull();
    expect(await screen.findByText('9-cash')).toBeTruthy();
    expect(screen.getByText('Journalize cashs')).toBeTruthy();
    expect((screen.getByRole('checkbox') as HTMLInputElement).checked).toBe(false);
  });

  it('is not there for a person who journalizes nothing', async () => {
    offers([]);
    open();
    await screen.findByText('1-inv');
    expect(screen.queryByLabelText('What to journalize')).toBeNull();
  });
});
