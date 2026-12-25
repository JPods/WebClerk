/** The Gantt print is written into a window of this site: record text must arrive as text (D3-01). */
import { describe, expect, it, vi } from 'vitest';

vi.mock('@/api/axios', () => ({ default: {} }));
vi.mock('@/api/wcapi', () => ({ getRecords: vi.fn(), manageAction: vi.fn(), recordPath: () => '/x/' }));
import { ganttBarsPage, ganttTablePage } from './ganttPrint';

const MARK = '<i class="marker">x</i>';
const day = 86400000;
const task = (id: string, days: number) => ({
  id, text: `${id} ${MARK}`, start: new Date(Date.now()), end: new Date(Date.now() + days * day), progress: 0.5,
  priority: MARK, columnId: MARK, assignedTo: [{ id: 1, name: '<i' }], projectId: '7', projectName: MARK, apiId: id,
}) as any;
const projects = [
  { id: '7', name: `Named ${MARK}`, prefs: { action: { color: MARK } } },
  { id: '8', intent: `Intended ${MARK}`, parent_id: 7 },
] as any;

describe.each([['the table page', ganttTablePage], ['the bars page', ganttBarsPage]])('%s', (_name, page) => {
  const html = page([task('bar', 5), task('milestone', 0)], projects, ['7', '8']);
  const doc = new DOMParser().parseFromString(html, 'text/html');

  it('shows task text, project names and initials as they were typed', () => {
    for (const words of ['bar', 'milestone', 'Named', 'Intended']) expect(doc.body.textContent).toContain(`${words} ${MARK}`);
    expect(doc.title).toContain(`Named ${MARK}`);
    expect(html).toContain('&lt;I</span>');
  });
  it('makes no element of them', () => {
    expect(doc.querySelectorAll('.marker, i')).toHaveLength(0);
    expect(doc.scripts).toHaveLength(0);
    expect(html).not.toContain('<i class');
  });
});
