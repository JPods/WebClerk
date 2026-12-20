/** Demo email goes to the tester's own address (Bill, 2026-12-20): where it is filled in, and how
 *  a person learns that an email was not sent. */
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { Provider } from 'react-redux';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import apiClient, { tellEmailNotSent } from '@/api/axios';
import { store } from '@/store';
import { clearUser, setLoading, setUser, type User } from '@/store/slices/authSlice';
import { DemoEmailButton, DemoEmailPanel } from './DemoEmail';

const NOT_YET = { mode: 'demo', address: '', why: 'no_demo_address', message: 'Fill it in.' };
const answer = (demo_email: object) => ({ data: { data: { demo_email } } }) as never;

const show = async (demo_email: object) => {
  vi.spyOn(apiClient, 'get').mockResolvedValue(answer(demo_email));
  store.dispatch(setUser({ id: 7, email: 'ann@staff.test', role: 'admin', name_first: 'Ann', name_last: '' } as User));
  store.dispatch(setLoading(false));
  render(<Provider store={store}><DemoEmailButton /><DemoEmailPanel /></Provider>);
  await act(async () => { await Promise.resolve(); });
};
const told = () => act(() => tellEmailNotSent({ headers: { 'x-wc-email-not-sent': '{"no_demo_address": "Fill it in."}' } } as never));

describe('DemoEmail', () => {
  beforeEach(() => { store.dispatch(clearUser()); });
  afterEach(() => { cleanup(); vi.restoreAllMocks(); });

  it('shows nothing on live data', async () => {
    await show({ mode: 'real', address: '', why: '', message: '' });
    expect(screen.queryByRole('button')).toBeNull();
  });

  it('opens by itself when an email was not sent, offers the login email, and saves what is chosen', async () => {
    await show(NOT_YET);
    expect(screen.getByRole('button').textContent).toBe('Demo email: fill in');
    told();
    expect(screen.getByRole('alertdialog').textContent).toContain('An email was not sent');
    expect(screen.getByText('Fill it in.')).toBeTruthy();
    const input = screen.getByRole('textbox') as HTMLInputElement;
    expect(input.value).toBe('');                       // offered, never filled in for them
    fireEvent.click(screen.getByText(/Use my login email/));
    expect(input.value).toBe('ann@staff.test');
    const patch = vi.spyOn(apiClient, 'patch').mockResolvedValue(answer({ ...NOT_YET, address: 'ann@staff.test', why: '' }));
    fireEvent.click(screen.getByText('Save'));
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
    expect(patch).toHaveBeenCalledWith('/wcapi/me/', { demo_email: 'ann@staff.test' });
    expect(screen.getByRole('button').textContent).toBe('Demo email: ann@staff.test');
  });

  it('says why when the server cannot tell what the data is, and asks for no address', async () => {
    await show({ mode: 'stopped', address: '', why: 'data_set_unclear', message: 'It is not certain.' });
    fireEvent.click(screen.getByText('Email is off'));
    expect(screen.getByRole('alertdialog').textContent).toContain('It is not certain.');
    expect(screen.queryByRole('textbox')).toBeNull();
  });
});
