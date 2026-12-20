/** The card says what the server took: its reply holds the command's answer in data.result. */
import { afterEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';

const { post, toast } = vi.hoisted(() => ({ post: vi.fn(), toast: vi.fn() }));
vi.mock('react-redux', () => ({ useDispatch: () => (a: any) => toast(a.payload.message) }));
vi.mock('@/api/axios', () => ({ default: { post } }));
vi.mock('@/api/wcapi', () => ({ getRecord: vi.fn(), saveRecord: vi.fn(), refusedFrom: () => null }));
vi.mock('./CommunicationCard', () => ({ default: () => null }));
import PrimaryContactCard from './PrimaryContactCard';

// As apps/core/views/channel_view.py answers /wcapi/customer/9/from_contact/.
const reply = (result: object) => ({ data: { status: 'success', data: { record: { id: 9 }, result }, message: null } });
afterEach(cleanup);

it.each([
  ['bill-to', { contact_id: 7, set: ['bill_to'], filled: [], version: 3 }, 'customer takes contact #7: bill-to set'],
  ['fill', { contact_id: 7, set: [], filled: ['phone'], version: 3 }, 'customer takes contact #7: filled phone'],
  ['fill', { contact_id: 7, set: [], filled: [], version: 3 }, 'customer takes contact #7: nothing was missing'],
])('%s', async (button, result, said) => {
  post.mockResolvedValue(reply(result));
  render(<PrimaryContactCard model="customer" org={{ id: 9, version: 2, refs: { links: { contact: [{ id: 7, name: 'Al' }] } } }}
    anchor={new DOMRect()} onOpenContact={() => {}} onChanged={() => {}} onClose={() => {}} />);
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: button })); });
  expect(toast).toHaveBeenLastCalledWith(said);
});
