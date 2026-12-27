// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { Provider } from 'react-redux';
import { configureStore } from '@reduxjs/toolkit';
import { MemoryRouter } from 'react-router-dom';

const post = vi.fn();
vi.mock('@/api/axios', () => ({ default: { post: (...a: unknown[]) => post(...a) }, authClient: {} }));
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({ hasModelAccess: () => true }) }));

import WorkflowSelect from '../WorkflowSelect';

const store = () => configureStore({ reducer: { auth: () => ({ user: { role: 'admin' } }) } });
const refusal = (details: object) => ({ response: { status: 409, data: {
  message: 'This contact has already chosen a password.', error: { code: 'has_login', details } } } });
const invite = () => {
  render(<MemoryRouter><Provider store={store()}><WorkflowSelect modelName="contact" record={{ id: 9, email: 'pat@example.com' }} /></Provider></MemoryRouter>);
  fireEvent.change(screen.getByRole('combobox'), { target: { value: 'invite' } });
};

describe('Invite on a person who has a password offers the link to a new one', () => {
  beforeEach(() => { post.mockReset(); });

  it('emails that link when the person agrees', async () => {
    const asked = vi.spyOn(window, 'confirm').mockReturnValue(true);
    post.mockRejectedValueOnce(refusal({ command: 'reset' })).mockResolvedValueOnce({ data: { message: 'a link is on its way' } });
    invite();
    await waitFor(() => expect(post).toHaveBeenCalledWith('/wcapi/reset/', { email: 'pat@example.com' }));
    expect(asked.mock.calls.pop()?.[0]).toContain('Email that link to pat@example.com');
  });

  it('offers nothing to send when the server says none can be sent', async () => {
    const asked = vi.spyOn(window, 'confirm').mockReturnValue(true);
    asked.mockClear();
    post.mockRejectedValueOnce(refusal({}));
    invite();
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    expect(asked).toHaveBeenCalledTimes(1);
  });
});
