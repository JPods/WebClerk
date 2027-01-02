/** The Alice dashboard's links open what they name, and what has nothing behind it is not offered (Bill, 2027-01-01). */
import { existsSync, readdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';

const h = vi.hoisted(() => ({ getRecord: vi.fn(), getRecords: vi.fn(), createRecord: vi.fn(), ensureWindow: vi.fn(), quizzes: [] as unknown[] }));
vi.mock('@/api/wcapi', async (real) => ({ ...(await real<object>()), getRecord: h.getRecord, getRecords: h.getRecords,
  createRecord: h.createRecord, mayEditRecord: async () => false }));
vi.mock('@/store/hooks', () => ({ useAppSelector: (pick: (s: unknown) => unknown) => pick({ auth: { user: { id: 1, email: 'a@example.com' } } }) }));
vi.mock('@/context/WindowManagerContext', () => ({ useWindowManager: () => ({ ensureWindow: h.ensureWindow, activateWindow: vi.fn() }) }));
import AliceDashboard from './AliceDashboard';
import { MemoryRouter } from 'react-router';
import { consoleCapture } from '@/utils/consoleCapture';

const as = (role: string) => vi.mocked(localStorage.getItem).mockImplementation((key) => (key === 'userProfile' ? JSON.stringify({ id: 1, role }) : null));
const open = async (tab = '') => {
  window.history.replaceState({}, '', `/alice-dashboard${tab && `?tab=${tab}`}`);
  render(<MemoryRouter><AliceDashboard /></MemoryRouter>);
  await screen.findByText('Alice Dashboard');
};
beforeEach(() => {
  h.quizzes = []; h.ensureWindow.mockReset();
  h.createRecord.mockReset().mockResolvedValue({});
  h.getRecord.mockReset().mockResolvedValue({ record: { id: 13, body: 'Every dollar gets its own Cash record.' } });
  h.getRecords.mockReset().mockImplementation(async (model: string, params: any) => {
    if (model === 'document' && params.id) throw new Error('Request failed with status code 400');      // the server's answer to ?id=
    if (model === 'document') return { results: params.target_model ? [] : [{ id: 13, name: 'Cash Application' }] };
    if (params.name__startswith) return { results: h.quizzes };
    if (params.purpose === 'wc:model') return { results: [{ id: 1, parent_model: 'gl_journal', config: { help: { tips: [
      { id: 'gl-02', title: 'Export', body: 'b', link: '/tools/journal_formatter.html', link_label: 'Open Journal Formatter' }] } } }] };
    return { results: [] };
  });
});
afterEach(() => { cleanup(); vi.mocked(localStorage.getItem).mockReset(); vi.unstubAllGlobals(); });

it('opens a document by its own address', async () => {
  await open('reference');
  fireEvent.click(await screen.findByText('Cash Application'));
  expect(await screen.findByText('Every dollar gets its own Cash record.')).toBeTruthy();
  expect(h.getRecord).toHaveBeenCalledWith('document', 13);
});

it('opens the Journal Formatter in its own browser tab, not as a page of the app', async () => {
  await open();
  const link = screen.getByText('Open Journal Formatter').closest('a');
  expect([link?.getAttribute('href'), link?.target]).toEqual(['/tools/journal_formatter.html', '_blank']);
});

it('lists the charts this release ships, each once, and counts them from the list', async () => {
  await open('training');
  const charts = screen.getAllByRole('link').map((a) => a.getAttribute('href') || '').filter((a) => a.includes('/flowcharts/'))
    .map((a) => a.split('/').pop()!);
  const folder = resolve(__dirname, '../../../../backend/static/training/flowcharts');
  expect(existsSync(folder)).toBe(true);
  expect([...charts].sort()).toEqual(readdirSync(folder).filter((f) => f.endsWith('.pdf')).sort());
  expect(screen.getByText(new RegExp(`^${charts.length} charts`))).toBeTruthy();
  expect(screen.getByText(`${charts.length} flowcharts + training documents`)).toBeTruthy();
});

it('names the same tabs in the Table of Contents as in the row of tabs', async () => {
  await open();
  const contents = screen.getByText('Table of Contents').closest('details')!;
  const names = within(contents).getAllByRole('button').map((b) => b.firstElementChild!.textContent);
  expect(names).toEqual([...names].sort());
  for (const name of names) expect(screen.getAllByRole('button').filter((b) => !contents.contains(b) && b.textContent === name)).toHaveLength(1);
  const pages = within(contents).getAllByRole('link');
  expect(within(contents).getByText(new RegExp(`^${names.length + pages.length} tabs`))).toBeTruthy();
});

it('opens the Flight Simulator from the row of tabs and from the Table of Contents (Bill, 2027-01-02)', async () => {
  await open('flight-simulator');
  const links = screen.getAllByRole('link', { name: /^Flight Simulator/ });
  expect(links.map((a) => a.getAttribute('href'))).toEqual(['/flight-simulator', '/flight-simulator']);
  expect(screen.getByText('Open Journal Formatter')).toBeTruthy();     // it is a page, not a tab an address can name
});

it('shows the reference on its own tab alone; on every other tab only Ask Alice follows what the tab is for', async () => {
  as('admin');
  await open();
  const bar = screen.getByText('Table of Contents').closest('details')!.nextElementSibling as HTMLElement;
  const reference = () => [screen.queryAllByText('Cash Application').length, screen.queryAllByText('How to Extend Alice').length,
    screen.queryAllByText(/^MCP Server Integration Guide/).length];
  for (const tab of within(bar).getAllByRole('button')) {
    fireEvent.click(tab);
    const name = tab.textContent!.replace(/ \(.*\)$/, '');
    if (name === 'Reference') { await screen.findByText('Cash Application'); expect(reference()).toEqual([1, 1, 1]); }
    else expect([name, reference()]).toEqual([name, [0, 0, 0]]);
    const after = [...bar.parentElement!.children].slice([...bar.parentElement!.children].indexOf(bar) + 1);
    expect(after[after.length - 1].querySelector('[placeholder="Ask Alice anything..."]')).not.toBeNull();
    expect(after[0].querySelector('[placeholder="Ask Alice anything..."]')).toBeNull();
  }
});

it('lists every document the installation holds, however many, and says so when some did not come', async () => {
  const held = Array.from({ length: 1201 }, (_, i) => ({ id: i + 1, name: `Document ${i + 1}` }));
  const answer = h.getRecords.getMockImplementation()!;
  let given = held;
  h.getRecords.mockImplementation(async (model: string, params: any) => (model === 'document' && !params.target_model
    ? { results: given.slice(params.offset, params.offset + params.limit), total: held.length } : answer(model, params)));
  await open('reference');
  expect(await screen.findByText('Document 1201')).toBeTruthy();
  cleanup();
  given = held.slice(0, 200);
  await open('reference');
  expect(await screen.findByText(/The documents were not loaded: read 200 of the list's 1201/)).toBeTruthy();
});

it('shows the whole picture above the flowcharts, from a file this install carries', async () => {
  await open('training');
  const picture = screen.getByRole('img', { name: /^How WebClerk fits together/ });
  const src = picture.getAttribute('src')!;
  expect(existsSync(resolve(__dirname, '../../../public', `.${src}`))).toBe(true);
  expect(picture.closest('a')?.getAttribute('href')).toBe(src);
  expect(picture.compareDocumentPosition(screen.getByText('Master Commerce Flow')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});

it('does not offer the guided spotlight or the import form', async () => {
  await open('training');
  expect(screen.queryByText('Guided Spotlight')).toBeNull();
  cleanup();
  await open('import');
  expect(screen.getByText('1. Two doors')).toBeTruthy();
  expect(screen.queryByText('Analyze')).toBeNull();
});

it('asks the server for this person\'s open Actions, and counts all of them, not the ones shown', async () => {
  const read = h.getRecords.getMockImplementation()!;
  h.getRecords.mockImplementation(async (model: string, params: any) => (model === 'action'
    ? { results: [{ id: 5, action: { en: 'Call Ann' }, priority: 1 }], total: 31 } : read(model, params)));
  await open('actions');
  expect(await screen.findByText('Call Ann')).toBeTruthy();
  const [, asked] = h.getRecords.mock.calls.find(([model]) => model === 'action')!;
  expect(asked).toMatchObject({ assigned_to__contains: '[{"id":1}]', exclude__status__in: 'complete,canceled' });
  expect(asked).not.toHaveProperty('kanban_column');
  expect(screen.getByText('The first 1 of 31, highest priority first.')).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Basics' })).toBeTruthy();     // the tabs carry no counts (Bill, 2027-01-02)
});

describe('the Documents tab', () => {
  it('says how a file is added and checked, and does not offer cloud storage as working', async () => {
    await open('library');
    expect(screen.getByRole('heading', { name: 'Documents' })).toBeTruthy();
    expect(screen.getByText('Quarantine:')).toBeTruthy();
    expect(screen.getByText('Cloud storage:').closest('li')?.textContent).toContain('not available yet');
    expect(screen.getByRole('link', { name: 'Held documents' }).getAttribute('href')).toBe('/held-documents');
    expect(screen.queryByText('Cloud Transfer')).toBeNull();
    expect(screen.getByText(/planned for 3\.1$/)).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Your Connection records' }).getAttribute('href')).toBe('/db/connection');
  });
});

describe('the Quiz tab', () => {
  it('is not offered with no questions, whatever the address asks for', async () => {
    h.quizzes = [{ id: 4, name: 'alice-employee-qa-empty', config: { questions: [] } }];
    await open('quiz');
    expect(screen.queryAllByText('Quiz')).toHaveLength(0);
    expect(screen.getByText('Open Journal Formatter')).toBeTruthy();
  });
  it('is offered when a question exists, and shows it', async () => {
    h.quizzes = [{ id: 4, name: 'alice-employee-qa-stock', config: { questions: [{ ida: '4-1', question: 'What is on hand?', answers: [] }] } }];
    await open('quiz');
    fireEvent.click(await screen.findByText('stock'));
    expect(await screen.findByText('What is on hand?')).toBeTruthy();
  });
});

it('shows the system and the data under one Health tab, with no Console or Data Quality tab', async () => {
  await open('health');
  expect(screen.getByText('Browser errors')).toBeTruthy();
  expect(screen.getByText('Phone corrections')).toBeTruthy();
  expect(screen.getByRole('link', { name: 'Proposed corrections' }).getAttribute('href')).toBe('/db/alice_observation?layout=cleanup');
  expect(screen.queryByText('Email Validation')).toBeNull();     // named as automated; nothing runs it
  for (const gone of ['Console', 'System Health', 'Data Quality', 'Start Capture', 'Send to Alice']) expect(screen.queryByText(gone)).toBeNull();
});

describe('browser errors go to Alice without a tab', () => {
  it('not from a person whose log she does not take', async () => {
    as('sales');
    expect(await consoleCapture.sendToAlice('x')).toBe(false);
    expect(h.createRecord).not.toHaveBeenCalled();
  });
  it('from an admin, and says whether they arrived', async () => {
    as('admin');
    expect(await consoleCapture.sendToAlice('x')).toBe(true);
    h.createRecord.mockRejectedValue(new Error('down'));
    expect(await consoleCapture.sendToAlice('x')).toBe(false);
  });
});
