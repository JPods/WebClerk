// @vitest-environment jsdom
// An invoice about to post without a cost its lines hold is warned of before it posts, on each button that posts one,
// and the person goes on or stops (Bill, 2027-01-01, Q931: "warn").
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { Provider } from 'react-redux';
import { configureStore } from '@reduxjs/toolkit';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

const { post } = vi.hoisted(() => ({ post: vi.fn() }));
vi.mock('@/api/axios', () => ({ default: { post, get: vi.fn().mockResolvedValue({ data: { data: { results: [] } } }) }, authClient: {} }));
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({ hasModelAccess: () => true }) }));
vi.mock('@/components/common/RecordLink', () => ({ default: ({ label }: { label: string }) => <span>{label}</span> }));
vi.mock('@/components/common/ValueLabel', () => ({ default: ({ value }: { value: string }) => <span>{value}</span> }));

import WorkflowSelect from '@/components/common/WorkflowSelect';
import JournalEntriesPanel from '../JournalEntriesPanel';
import JournalizeReport, { postQuestion, type ReportRow } from '../JournalizeReport';

const SAID = '1023-inv posts no cost for line 1 (AF-2011): no stock movement or shortage stands behind it. Missing cost: 62.79.';
const entries = [{ account: '4000', name: 'Sales', debit: 0, credit: 5, purpose: '' }];
const preview = (warning?: string) => ({ posted: false, may_post: true, entries, debits: 5, credits: 5, balanced: true, note: '', ...(warning ? { warning } : {}) });
const serve = (warning?: string) => post.mockImplementation(async (url: string) => ({ data: { data: { result: url.includes('journal_preview') ? preview(warning) : { created: 2 } } } }));
const posted = () => post.mock.calls.filter(([url]) => url.endsWith('/journalize/')).length;
const answer = (...yes: boolean[]) => { const c = vi.spyOn(window, 'confirm'); yes.forEach((y) => c.mockReturnValueOnce(y)); return c; };
afterEach(() => { cleanup(); vi.restoreAllMocks(); post.mockReset(); });

describe('the invoice\'s Journalize', () => {
  const choose = () => {
    const store = configureStore({ reducer: { auth: () => ({ user: { role: 'accounting' } }), toast: (s: unknown = null) => s } });
    render(<MemoryRouter><Provider store={store}>
      <WorkflowSelect modelName="invoice" record={{ id: 7, status: 'released', version: 1 }} mayEdit onRefresh={vi.fn()} />
    </Provider></MemoryRouter>);
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'journalize' } });
  };
  it('warns, and posts nothing when the person stops', async () => {
    serve(SAID);
    const asked = answer(true, false);
    choose();
    await waitFor(() => expect(asked).toHaveBeenLastCalledWith(`${SAID}\n\nJournalize it anyway?`));
    await new Promise((r) => setTimeout(r, 20));
    expect(posted()).toBe(0);
  });
  it('posts when the person goes on', async () => {
    serve(SAID);
    answer(true, true);
    choose();
    await waitFor(() => expect(posted()).toBe(1));
  });
  it('asks nothing more when there is nothing to warn of, or the preview does not answer', async () => {
    serve();
    const asked = answer(true);
    choose();
    await waitFor(() => expect(posted()).toBe(1));
    expect(asked).toHaveBeenCalledTimes(1);
    cleanup();
    post.mockImplementation(async (url: string) => { if (url.includes('journal_preview')) throw new Error('down'); return { data: { data: { result: {} } } }; });
    asked.mockReturnValueOnce(true);
    choose();
    await waitFor(() => expect(posted()).toBe(2));
  });
});

it('the simulator\'s Post shows the warning beside the entry and asks', async () => {
  serve(SAID);
  const asked = answer(false);
  render(<JournalEntriesPanel docs={[{ model: 'invoice', id: 7, ida: '1023-inv' }]} onPosted={vi.fn()} />);
  expect(await screen.findByText(SAID)).toBeTruthy();
  fireEvent.click(screen.getByText('Post'));
  expect(asked).toHaveBeenCalledWith(`${SAID}\n\nPost it anyway?`);
  expect(posted()).toBe(0);
});

describe('the Journalize page', () => {
  const row = (id: number, warning?: string): ReportRow => ({ id, ida: `${id}-inv`, status: '', party: '', total: 5, dt_created: 0, waiting: '', preview: preview(), warning });
  it('shows it on the row, which stays ready, and in the question before posting', async () => {
    post.mockResolvedValue({ data: { data: { result: { model: 'invoice', rows: [row(1, SAID), row(2)], ready: 2, waiting: 0, total: 2, limit: 200, may_post: true } } } });
    const asked = answer(false);
    render(<MemoryRouter initialEntries={['/journalize/invoice']}><Routes><Route path="/journalize/:model" element={<JournalizeReport />} /></Routes></MemoryRouter>);
    expect(await screen.findByText(SAID)).toBeTruthy();
    fireEvent.click(screen.getByText('Tick all ready'));
    const before = post.mock.calls.length;
    fireEvent.click(screen.getByText('Post 2'));
    expect(asked.mock.calls[0][0]).toContain(SAID);
    expect(post.mock.calls.length).toBe(before);
  });
  it('asks as before when no ticked row has one, and counts what it does not list', () => {
    expect(postQuestion('invoice', [row(1, SAID), row(2)], [2])).toBe('Post 1 invoice to the GL? Each posted record locks.');
    const many = Array.from({ length: 7 }, (_, i) => row(i + 1, `w${i + 1}`));
    const said = postQuestion('invoice', many, many.map((r) => r.id));
    expect(said).toContain('w5\n\nAnd 2 more with a warning on their row.\n\nPost anyway?');
    expect(said).not.toContain('w6');
  });
});
