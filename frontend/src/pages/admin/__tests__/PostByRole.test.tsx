/* L2c-040: Post is offered to whoever the server says may post, from the journalize command's own role list. */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

const runCommand = vi.fn();
const manageAction = vi.fn();
vi.mock('@/api/wcapi', async (real) => ({ ...(await real() as object),
  runCommand: (...a: unknown[]) => runCommand(...a), manageAction: (...a: unknown[]) => manageAction(...a),
  getRecords: () => Promise.resolve({ results: [] }) }));
vi.mock('@/apps/common/components/panels/DbColumns', () => ({ DbColumns: () => null }));
vi.mock('@/components/common/RecordLink', () => ({ default: () => null, RecordLink: () => null }));
vi.mock('@/components/common/ValueLabel', () => ({ default: () => null, ValueLabel: () => null }));
import JournalEntriesPanel from '../JournalEntriesPanel';
import JournalizeReport from '../JournalizeReport';

const entry = { account: '1200', name: 'Receivables', debit: 10, credit: 0, purpose: 'ar' };
const preview = { posted: false, entries: [entry], debits: 10, credits: 10, balanced: true, note: '' };
const report = { model: 'invoice', ready: 1, waiting: 0, total: 1, limit: 200,
  rows: [{ id: 5, ida: '5-inv', status: 'released', party: '', total: 10, dt_created: 1, waiting: '', preview }] };

describe('Post', () => {
  beforeEach(() => { runCommand.mockReset(); manageAction.mockReset(); });

  it.each([[true, 1], [false, 0]])('on the journal panel when may_post is %s', async (may_post, shown) => {
    runCommand.mockResolvedValue({ ...preview, may_post });
    render(<JournalEntriesPanel docs={[{ model: 'invoice', id: 5, ida: '5-inv' }]} onPosted={vi.fn()} />);
    await screen.findByText('Preview');
    expect(screen.queryAllByRole('button', { name: 'Post' })).toHaveLength(shown);
    expect(runCommand).toHaveBeenCalledWith('invoice', 5, 'journal_preview');
  });

  it.each([[true, 1], [false, 0]])('on the Journalize report when may_post is %s', async (may_post, shown) => {
    manageAction.mockResolvedValue({ result: { ...report, may_post } });
    render(<MemoryRouter initialEntries={['/journalize/invoice']}><Routes>
      <Route path="/journalize/:model" element={<JournalizeReport />} /></Routes></MemoryRouter>);
    await screen.findByText(/1 unposted/);
    expect(screen.queryAllByRole('button', { name: 'Tick all ready' })).toHaveLength(shown);
    expect(screen.queryAllByRole('checkbox')).toHaveLength(shown);
  });
});
