/** Document emails that did not go by themselves wait in one list, each with a Send (Bill, 2026-12-20). */
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { Provider } from 'react-redux';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import apiClient, { tellEmailNotSent } from '@/api/axios';
import { store } from '@/store';
import { clearUser, setLoading, setUser, type User } from '@/store/slices/authSlice';
import { UnsentEmailsButton, UnsentEmailsPanel } from './UnsentEmails';

const email = (id: number) => ({ model: 'quote', id, ida: `${id}-qt`, why: 'company_off', detail: 'Turned off.', subject: `Quote ${id}`, to: ['real@customer.test'], dt: 1 });
const answer = (result: object) => ({ data: { data: { result } } }) as never;
let list: ReturnType<typeof email>[];
let older: number;

const show = async (user: object = {}) => {
  store.dispatch(setUser({ id: 7, email: 'ann@staff.test', role: 'admin', name_first: 'Ann', name_last: '', ...user } as User));
  store.dispatch(setLoading(false));
  render(<Provider store={store}><MemoryRouter><UnsentEmailsButton /><UnsentEmailsPanel /></MemoryRouter></Provider>);
  await act(async () => { await Promise.resolve(); });
};
const told = (codes: object) => act(async () => { tellEmailNotSent({ headers: { 'x-wc-email-not-sent': JSON.stringify(codes) } } as never); });

describe('UnsentEmails', () => {
  beforeEach(() => {
    store.dispatch(clearUser());
    list = []; older = 0;
    vi.spyOn(apiClient, 'post').mockImplementation(async (url: string, body: any) => {
      if (url.endsWith('/send_email/') || url.endsWith('/dismiss_email/')) list = body.all ? [] : list.filter((e) => e.id !== body.record_id);
      return answer({ emails: list, older, sent: true, message: '' });
    });
  });
  afterEach(() => { cleanup(); vi.restoreAllMocks(); });

  it('shows nothing when every email went', async () => {
    await show();
    expect(screen.queryByRole('button')).toBeNull();
  });

  it('keeps one panel for many, says to whom and why, and sends one at a time', async () => {
    await show();
    for (const id of [1, 2, 3]) { list = [email(id), ...list]; await told({ kept_to_send: 'Turned off.' }); }
    expect(screen.getAllByRole('status')).toHaveLength(1);
    expect(screen.getByRole('heading').textContent).toBe('3 emails were not sent');
    expect(screen.getAllByText('To: real@customer.test')).toHaveLength(3);
    expect(store.getState().demoEmail.open).toBe(false);          // the demo panel is another matter
    fireEvent.click(screen.getAllByText('Send')[0]);
    await waitFor(() => expect(screen.getByText('Sent: Quote 3')).toBeTruthy());
    expect(apiClient.post).toHaveBeenLastCalledWith('/wcapi/contact/7/send_email/', { model: 'quote', record_id: 3 });
    expect(screen.getByRole('heading').textContent).toBe('2 emails were not sent');
  });

  it('closing keeps the count, and what waited is there after a reload', async () => {
    list = [email(1)]; older = 4;
    await show();
    expect(screen.queryByRole('status')).toBeNull();
    fireEvent.click(screen.getByText('Unsent email: 5'));
    expect(screen.getByRole('status').textContent).toContain('And 4 older ones');
    fireEvent.click(screen.getByText('Close, keep the list'));
    expect(screen.queryByRole('status')).toBeNull();
    expect(screen.getByText('Unsent email: 5')).toBeTruthy();
  });

  it('asks nothing for a portal customer', async () => {
    await show({ is_portal: true });
    expect(apiClient.post).not.toHaveBeenCalled();
  });
});
