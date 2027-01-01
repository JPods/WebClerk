/** The touch dialog's contact is chosen by name with the standard lookup (Bill, Q903, 2026-12-30). The compact form
 *  showed the contact's name and could not change it; the full dialog had a search of its own. Both now use
 *  LookupWidget, and the touch is saved with the chosen contact's id: the server writes the rest. */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({ getRecord: vi.fn(), getRecords: vi.fn(), saveRecord: vi.fn(), createRecord: vi.fn() }));
vi.mock('@/api/wcapi', () => api);
vi.mock('@/apps/common/components/panels/ContactPanel', () => ({ ContactPanel: () => null }));
vi.mock('@/services/madeIn', () => ({ makeIn: vi.fn() }));
vi.mock('@/hooks/useAddOrg', () => ({ ORGS: ['customer', 'vendor', 'manufacturer', 'rep'], useAddOrg: () => vi.fn() }));

import { TouchForm, type TouchFormContext } from '../TouchForm';

const ADA = { id: 41, ida: 'CON-41', attention: 'Ada Lovelace', phone: '555-0141', email: 'ada@example.com' };
const BOB = { id: 42, ida: 'CON-42', attention: 'Bob Stone', phone: '', email: 'bob@example.com' };
const ctx: TouchFormContext = { model: 'customer', recordId: 9, contactId: ADA.id, contactName: ADA.attention, contactPhone: ADA.phone,
  contactEmail: ADA.email, orgId: 9, orgModel: 'customer', defaultSubject: 'Hello' };

beforeEach(() => {
  for (const f of Object.values(api)) f.mockReset();
  api.getRecord.mockImplementation(async (_model: string, id: number) => ({ record: id === BOB.id ? BOB : ADA }));
  api.getRecords.mockImplementation(async (model: string, asked: any) =>
    ({ results: model === 'contact' && asked?.keyword === 'Bo' ? [BOB] : [] }));
  api.createRecord.mockResolvedValue({ id: 700 });
});
afterEach(cleanup);

const box = (field: string) => document.querySelector(`[data-wc="touch-${field}"] input`) as HTMLInputElement;
const type = (field: string, text: string) => { fireEvent.focus(box(field)); fireEvent.change(box(field), { target: { value: text } }); };

it('the compact form is opened with the record\'s contact, as before', async () => {
  render(<TouchForm mode="inline" ctx={ctx} onClose={() => undefined} />);
  await waitFor(() => expect(box('contact_id').value).toBe('Ada Lovelace'));
});

it('typing a name in the compact form lists the contacts that match, by a search through wcapi', async () => {
  render(<TouchForm mode="inline" ctx={ctx} onClose={() => undefined} />);
  type('contact_id', 'Bo');
  expect(await screen.findByText('Bob Stone')).toBeTruthy();
  expect(api.getRecords).toHaveBeenCalledWith('contact', { keyword: 'Bo', limit: 10 });
});

it('choosing one changes the touch\'s contact, and the touch is saved with it', async () => {
  render(<TouchForm mode="inline" ctx={ctx} onClose={() => undefined} />);
  type('contact_id', 'Bo');
  fireEvent.click(await screen.findByText('Bob Stone'));
  await waitFor(() => expect(box('contact_id').value).toBe('Bob Stone'));
  expect(screen.queryByText(/555-0141/)).toBeNull();          // Ada's number is not offered for Bob, who has none
  fireEvent.click(screen.getByText('Log Only'));
  await waitFor(() => expect(api.createRecord).toHaveBeenCalled());
  expect(api.createRecord.mock.calls[0][0]).toBe('touch');
  expect(api.createRecord.mock.calls[0][1]).toMatchObject({ contact_id: BOB.id });
});

it('a name that matches nobody says so, and the touch keeps the contact it had', async () => {
  render(<TouchForm mode="inline" ctx={ctx} onClose={() => undefined} />);
  type('contact_id', 'Zzz');
  expect(await screen.findByText('No matches')).toBeTruthy();
  fireEvent.click(screen.getByText('Log Only'));
  await waitFor(() => expect(api.createRecord).toHaveBeenCalled());
  expect(api.createRecord.mock.calls[0][1]).toMatchObject({ contact_id: ADA.id });
});

it('the full dialog\'s two parties are the same lookup, labelled by their fields', async () => {
  render(<TouchForm mode="dialog" ctx={ctx} onClose={() => undefined} />);
  expect(screen.getByRole('button', { name: 'contact_id' })).toBeTruthy();
  expect(screen.getByRole('button', { name: 'logged_by' })).toBeTruthy();
  expect(box('contact_id').placeholder).toBe('search contact...');
  expect(box('logged_by').placeholder).toBe('search contact...');
  type('contact_id', 'Bo');
  fireEvent.click(await screen.findByText('Bob Stone'));
  await waitFor(() => expect(box('contact_id').value).toBe('Bob Stone'));
  expect(screen.getByText(/bob@example.com/)).toBeTruthy();
});

it('the Email links write a space in the subject as %20: a mail program shows a + as a plus sign', async () => {
  render(<TouchForm mode="inline" ctx={{ ...ctx, defaultSubject: 'Order 1+1 is ready' }} onClose={() => undefined} />);
  await waitFor(() => expect(box('contact_id').value).toBe('Ada Lovelace'));
  fireEvent.change(screen.getByDisplayValue('☎ Call'), { target: { value: 'email' } });
  const links = [...document.querySelectorAll('a[href^="mailto:"]')].map((a) => a.getAttribute('href'));
  expect(links).toEqual(Array(2).fill('mailto:ada@example.com?subject=Order%201%2B1%20is%20ready'));
});
