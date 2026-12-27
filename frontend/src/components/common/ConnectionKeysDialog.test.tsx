import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import ConnectionKeysDialog, { SHOWN_FOR_MS, typedKeys } from './ConnectionKeysDialog';
import { ACTION_CONFIGS } from './WorkflowSelect';

const found = {
  status: 'draft', developer_portal: '', keys: [
    { name: 'client_id', label: 'Client ID', needed: true, set: true, enter: true },
    { name: 'client_secret', label: 'Client secret', needed: true, set: false, enter: true },
    { name: 'sync_key', label: 'Sync key', needed: false, set: true, enter: false }] };
const open = (props = {}) => render(
  <ConnectionKeysDialog onCancel={() => {}} onKeep={() => {}} load={async () => found} {...props} />);

describe('ConnectionKeysDialog', () => {
  afterEach(() => vi.useRealTimers());

  it('sends only what was typed', async () => {
    const onKeep = vi.fn();
    open({ onKeep });
    const box = await screen.findByLabelText(/Client secret/);
    expect((screen.getByText('Keep keys') as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(box, { target: { value: ' typed ' } });
    fireEvent.click(screen.getByText('Keep keys'));
    expect(onKeep).toHaveBeenCalledWith({ client_secret: 'typed' });
  });
  it('has nothing to send when every box is blank', () => expect(typedKeys({ client_id: '  ' })).toBeNull());

  it('shows no way to see a key unless it is given one', async () => {
    open();
    await screen.findByLabelText(/Client secret/);
    expect(screen.queryByText(/^Show /)).toBeNull();
  });

  it('shows one key for a short time, then clears it, and stores and logs it nowhere', async () => {
    vi.useFakeTimers();
    const wrote = [vi.spyOn(Storage.prototype, 'setItem'), ...(['log', 'info', 'debug', 'warn', 'error'] as const).map((m) => vi.spyOn(console, m))];
    const reveal = vi.fn(async (key: string) => ({ key, value: 'made-up-value' }));
    open({ reveal });
    await act(async () => {});
    expect(screen.queryByText('Show Client secret')).toBeNull();
    fireEvent.click(screen.getByText('Show Client ID'));
    await act(async () => {});
    expect(reveal).toHaveBeenCalledWith('client_id');
    expect(screen.getByText('made-up-value')).toBeTruthy();
    act(() => { vi.advanceTimersByTime(SHOWN_FOR_MS); });
    expect(screen.queryByText('made-up-value')).toBeNull();
    expect(wrote.flatMap((w) => w.mock.calls).flat().map(String).join()).not.toContain('made-up-value');
    wrote.forEach((w) => w.mockRestore());
  });

  it('says why a key was not shown', async () => {
    open({ reveal: async () => { throw { response: { data: { message: 'CONNECTION_KEYS_KEY is not set' } } }; } });
    fireEvent.click(await screen.findByText('Show Client ID'));
    expect((await screen.findByRole('alert')).textContent).toContain('CONNECTION_KEYS_KEY');
  });

  it('is offered to a superuser or admin, on any Connection', () => {
    const offered = ACTION_CONFIGS.connection[0].when!;
    const smtp = { config: { channel: 'smtp' } };
    expect(offered(smtp, { role: 'admin' })).toBe(true);
    expect(offered(smtp, { is_superuser: true })).toBe(true);
    expect(offered(smtp, { role: 'agent' })).toBe(false);
    expect(offered(smtp)).toBe(false);
  });
});
