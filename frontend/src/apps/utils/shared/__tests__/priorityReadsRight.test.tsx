/** Priority 1 is the highest, on every screen. Kanban cards, the counts over the board and the Gantt chart had maps of their own
 *  from 1 "low" to 4 "critical": "1 - Highest" showed as Low, and 4, 5 and 6 all as Critical (live walk 2027-01-01,
 *  Actions 38 and 41). The names are the model's list; here it is one a company has renamed. */
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { DndProvider } from 'react-dnd';
import { HTML5Backend } from 'react-dnd-html5-backend';

const LIST = ['1 - Highest', '2 - High', '3 - Medium', '4 - Ordinary', '5 - Low', '6 - Lowest'];
const api = vi.hoisted(() => ({ cards: [] as any[], asked: [] as any[], created: [] as any[] }));
vi.mock('@/api/wcapi', async (real) => ({ ...(await real() as object),
  getRecords: async (model: string, params: any) => {
    api.asked.push([model, params]);
    if (model === 'setting' && params.parent_model === 'action') return { results: [{ config: { selectlists: { priority: LIST.map((label, i) => ({ value: i + 1, label })) } } }] };
    return { results: model === 'action' ? api.cards : [] };
  },
  getRecord: async () => ({}), manageAction: vi.fn(),
  createRecord: async (model: string, body: any) => { api.created.push([model, body]); return { id: 9 }; }, submitToWchq: vi.fn(),
}));
vi.mock('@/api/axios', () => ({ default: { get: async () => ({ data: {} }) }, apiClient: {} }));
const state = { auth: { isAuthenticated: true, user: { id: 1, role: 'admin', is_staff: true } }, company: {} };
vi.mock('@/store/hooks', () => ({ useAppSelector: (f: any) => f(state), useAppDispatch: () => vi.fn() }));
vi.mock('react-redux', async (real) => ({ ...(await real() as object), useDispatch: () => vi.fn(), useSelector: (f: any) => f(state) }));
vi.mock('@/components/clock/ClockButton', () => ({ default: () => null }));
vi.mock('@/utils/dataSetInfo', () => ({ fetchSignedInSystemInfo: async () => ({}) }));
vi.mock('@/services/madeIn', () => ({ makeIn: vi.fn() }));
vi.mock('../../../core/models/action/pages/ActionFloatingWindow', () => ({ ActionFloatingWindow: () => null }));
vi.mock('../../kanban/ProjectContactManager', () => ({ ProjectContactManager: () => null }));
vi.mock('@/context/WindowManagerContext', () => ({ useWindowManager: () => ({ ensureWindow: vi.fn() }), useWindowManagerSafe: () => null }));

import { TaskCard } from '../../kanban/TaskCard';
import KanbanBoardPage from '../../kanban/KanbanBoardPage';
import { createBoardDataFromApi } from '../../kanban/kanbanDataMapper';
import { GanttTaskTemplate } from '../../gantt/GanttTaskTemplate';
import { ganttBarsPage } from '../../gantt/ganttPrint';
import { IssueReporter } from '@/components/IssueReporter';
import AliceDashboard from '@/pages/admin/AliceDashboard';

const card = (id: number, priority: number | null) => ({ id, action: { en: `Card ${id}` }, priority, kanban_column: 'Backlog', is_active: true });
beforeEach(() => {
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} unobserve() {} });
  api.cards = []; api.asked.length = 0; api.created.length = 0; });
afterEach(cleanup);

it.each([1, 2, 3, 4, 5, 6])('a card of priority %i is named as the list names it', async (priority) => {
  const [task] = Object.values(createBoardDataFromApi([card(38, priority)] as any).tasks);
  render(<DndProvider backend={HTML5Backend}><TaskCard task={task} columnId="c" index={0} onDragEnd={vi.fn()} /></DndProvider>);
  const badge = await screen.findByText(LIST[priority - 1]);
  expect(badge.className.includes('--db-badge-red-bg')).toBe(priority === 1);      // red is the highest, and only that
});

it('the counts over the board are one for each entry of the list, and add up to the cards', async () => {
  api.cards = [card(1, 1), card(2, 1), card(3, 4), card(4, 6), card(5, null), card(6, 9)];
  render(<MemoryRouter><KanbanBoardPage /></MemoryRouter>);
  const count = (key: string) => document.querySelector(`[data-wc="kanban-priority-${key}"]`)?.textContent;
  await waitFor(() => expect(count('1')).toBe('1 - Highest2/ 6 tasks'));
  await waitFor(() => expect(count('4')).toBe('4 - Ordinary1/ 6 tasks'));
  expect(['2', '3', '5', '6', 'none', '9'].map(count)).toEqual(['2 - High0/ 6 tasks', '3 - Medium0/ 6 tasks', '5 - Low0/ 6 tasks',
    '6 - Lowest1/ 6 tasks', 'none1/ 6 tasks', '91/ 6 tasks']);
});

it('a Gantt bar shows the number, its name on hover, and red for the highest only', async () => {
  const bar = (priority: number) => ({ id: priority, text: 'x', start: new Date(), end: new Date(Date.now() + 9e8), priority } as any);
  render(<GanttTaskTemplate data={bar(1)} />);
  const badge = (await screen.findAllByTitle('Priority: 1 - Highest')).find((e) => e.textContent === '1')!;
  expect(badge.style.backgroundColor).toBe('rgb(239, 68, 68)');
  cleanup();
  render(<GanttTaskTemplate data={bar(4)} />);
  expect((await screen.findAllByTitle('Priority: 4 - Ordinary')).some((e) => e.style.backgroundColor === 'rgb(239, 68, 68)')).toBe(false);
});

it('the printed chart shows the same number', () => {
  const task = { id: 1, text: 'x', start: new Date(), end: new Date(Date.now() + 9e8), priority: 1, projectId: '7' } as any;
  const doc = new DOMParser().parseFromString(ganttBarsPage([task], [{ id: '7', name: 'P' }] as any, ['7']), 'text/html');
  expect([...doc.querySelectorAll('span')].some((s) => s.textContent === '1' && s.getAttribute('style')!.includes('#ef4444'))).toBe(true);
});

it('the issue reporter offers the Action\'s own list and writes its number', async () => {
  render(<IssueReporter />);
  fireEvent.click(screen.getByLabelText('Report an issue'));
  await screen.findByRole('option', { name: '4 - Ordinary' });
  const priority = screen.getAllByRole('combobox').find((s) => s.textContent!.includes('Highest')) as HTMLSelectElement;
  expect([...priority.options].map((o) => o.text)).toEqual(LIST);
  expect(priority.selectedOptions[0].text).toBe('3 - Medium');
  fireEvent.change(priority, { target: { value: '1' } });
  const [title] = screen.getAllByRole('textbox');
  fireEvent.change(title, { target: { value: 'It broke' } });
  fireEvent.change(document.querySelector('textarea')!, { target: { value: 'badly' } });
  fireEvent.submit(document.querySelector('form')!);
  await waitFor(() => expect(api.created[0]?.[1].priority).toBe(1));
});

it('Alice\'s list of Actions asks for the highest first', async () => {
  render(<MemoryRouter><AliceDashboard /></MemoryRouter>);
  await waitFor(() => expect(api.asked.find(([model]) => model === 'action')?.[1].ordering).toBe('priority'));
});
