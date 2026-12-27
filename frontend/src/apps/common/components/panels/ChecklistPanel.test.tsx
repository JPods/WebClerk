/** A checklist is offered where the server says this person works one: a rep on their own quote or order, after
 *  its invoice too, and on no other record (Q744). */
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';

const { edits, given } = vi.hoisted(() => ({ edits: { fields: [] as string[] }, given: { editable: undefined as unknown } }));
vi.mock('react-redux', () => ({ useDispatch: () => vi.fn() }));
vi.mock('@/api/axios', () => ({ apiClient: { post: vi.fn() } }));
vi.mock('@/api/wcapi', () => ({ getRecords: vi.fn(), recordPath: () => '/', refusedFrom: () => ({ message: '' }) }));
vi.mock('@/context/PermissionsContext', () => ({
  usePermissions: () => ({ canEditField: (model: string, field: string) => model === 'question_answer' && edits.fields.includes(field) }) }));
vi.mock('./LinkedRecordsPanel', () => ({ LinkedRecordsPanel: ({ extraActions, groupSummary, extraColumns, editable }: any) => {
  given.editable = editable;
  const entry = { id: 1, purpose: 'checklist', round: 1, document_id: 3, question: 'Plumb?', answer: 'Yes', answer_ids: [] };
  return <div>{extraActions}{groupSummary([entry])}{extraColumns[0].render(entry)}</div>;
} }));
import { ChecklistPanel } from './ChecklistPanel';

const show = (mayChecklist: boolean) => render(<ChecklistPanel parentModel="order" parentId={5} mayChecklist={mayChecklist} />);
const buttons = () => screen.queryAllByRole('button').map((b) => b.textContent);
beforeEach(() => { edits.fields = ['answer', 'answer_ids']; });
afterEach(cleanup);

it('a rep on the document asks, answers and signs, and adds no question of their own', () => {
  show(true);
  expect(buttons()).toEqual(['+ checklist', 'sign off', 'sign off']);
  expect(screen.getByLabelText('Plumb?')).toBeTruthy();
  expect(given.editable).toBe(false);
});
it('where the server says no, nothing is offered', () => {
  edits.fields = [];
  show(false);
  expect(buttons()).toEqual([]);
  expect(screen.queryByLabelText('Plumb?')).toBeNull();
  expect(screen.getByText('Yes')).toBeTruthy();
});
it('sales also adds a question', () => {
  edits.fields = ['answer', 'question'];
  show(true);
  expect(given.editable).toBe(true);
});
