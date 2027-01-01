/** The JSON editor's model list (Bill, 2027-01-01: "a select list of model names. Choosing one displays the pydantic
 *  json for that model"). */
import { Provider } from 'react-redux';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';

const api = vi.hoisted(() => ({ getModelNames: vi.fn(), getModelJson: vi.fn() }));
vi.mock('@/api/wcapi', async (real) => ({ ...(await real<object>()), ...api }));

import { store } from '@/store';
import { hideToast } from '@/store/slices/toastSlice';
import { clearUser, setLoading, setUser } from '@/store/slices/authSlice';
import { runToastAction } from '@/utils/toastActions';
import JsonTreeApplet from './JsonTreeApplet';

const definition = (model: string) => ({ model, label: model, app: 'x', columns: [], withheld: model === 'item' ? 3 : 0, undefined: model === 'invoice' ? ['events'] : [],
  example: { totals: { total: 0 }, of: model }, schema: { totals: { type: 'object', description: `the sums of ${model}` } } });
const editor = () => screen.getByPlaceholderText(/Paste JSON here/) as HTMLTextAreaElement;
const shown = () => JSON.parse(editor().value);
const open = async () => { fireEvent.click(screen.getByText(/^Model/)); return await screen.findByLabelText('Model') as HTMLInputElement; };
const choose = async (name: string) => { await open(); fireEvent.click(screen.getByText(name, { selector: '.db-model-picker-item' })); await waitFor(() => expect(screen.getByText(`Model: ${name}`)).toBeTruthy()); };
const toast = () => store.getState().toast;

beforeEach(() => {
  api.getModelNames.mockReset().mockResolvedValue({ model_names: ['contact', 'invoice', 'invoice_line', 'item'] });
  api.getModelJson.mockReset().mockImplementation(async (m: string) => definition(m));
  act(() => { store.dispatch(hideToast()); store.dispatch(setUser({ id: 5, role: 'sales', is_portal: false } as never)); store.dispatch(setLoading(false)); });
  render(<Provider store={store}><JsonTreeApplet /></Provider>);
});
afterEach(cleanup);

it('filters as it is typed, and Enter shows the model in both panes', async () => {
  const box = await open();
  fireEvent.change(box, { target: { value: 'inv' } });
  expect([...document.querySelectorAll('.db-model-picker-item')].map((n) => n.textContent)).toEqual(['invoice', 'invoice_line']);
  fireEvent.keyDown(box, { key: 'ArrowDown' });
  fireEvent.keyDown(box, { key: 'Enter' });
  await waitFor(() => expect(shown()).toEqual(definition('invoice_line').example));
  expect(document.querySelector('.jt-tree-body')!.textContent).toContain('totals');
  expect(screen.queryByLabelText('Model')).toBeNull();
  expect(toast().open).toBe(false);                    // the sample was the page's own: nothing to offer back
});

it('switches between Example and Schema without asking again, and names a field with no definition', async () => {
  await choose('invoice');
  expect(screen.getByText('No definition: events')).toBeTruthy();
  fireEvent.click(screen.getByText('Schema'));
  expect(shown()).toEqual(definition('invoice').schema);
  fireEvent.click(screen.getByText('Example'));
  expect(shown()).toEqual(definition('invoice').example);
  expect(api.getModelJson).toHaveBeenCalledTimes(1);
  expect(toast().open).toBe(false);
});

it('offers back what the person had typed, whichever way it is replaced', async () => {
  fireEvent.change(editor(), { target: { value: '{"mine": ' } });      // half typed, not yet JSON
  await choose('invoice');
  expect(toast()).toMatchObject({ open: true, message: 'invoice replaced what was in the editor', action: { label: 'Undo' } });
  act(() => runToastAction(toast().action!.id));
  expect(editor().value).toBe('{"mine": ');
  await choose('invoice');
  act(() => { store.dispatch(hideToast()); });
  fireEvent.change(editor(), { target: { value: '{"edited": 1}' } });
  fireEvent.click(screen.getByText('Schema'));
  act(() => runToastAction(toast().action!.id));
  expect(shown()).toEqual({ edited: 1 });
});

it('a late answer for an earlier choice does not replace the later one', async () => {
  let late: (v: unknown) => void = () => undefined;
  api.getModelJson.mockImplementationOnce(() => new Promise((r) => { late = r; }));
  await open();
  fireEvent.click(screen.getByText('contact', { selector: '.db-model-picker-item' }));
  await choose('item');
  await act(async () => { late(definition('contact')); });
  expect(shown().of).toBe('item');
  expect(screen.getByText('Left out, your role does not view them: 3')).toBeTruthy();
});

it('shows the server\'s refusal and leaves the editor as it was', async () => {
  const before = editor().value;
  api.getModelJson.mockRejectedValue({ response: { status: 404, data: { message: 'There is no model named "item" that your role may view.' } } });
  await open();
  fireEvent.click(screen.getByText('item', { selector: '.db-model-picker-item' }));
  expect((await screen.findByRole('alert')).textContent).toContain('There is no model named "item"');
  expect(editor().value).toBe(before);
});

it('signed out there is no list and no request, and the page says what is true', () => {
  cleanup();
  act(() => { store.dispatch(clearUser()); });
  render(<Provider store={store}><JsonTreeApplet /></Provider>);
  expect(screen.queryByText(/^Model/)).toBeNull();
  expect(api.getModelNames).not.toHaveBeenCalled();
  expect(document.querySelector('.jt-footer')!.textContent).toContain('not sent to any server');
  expect(document.querySelector('.jt-footer')!.textContent).not.toContain('Choosing a model');
});
