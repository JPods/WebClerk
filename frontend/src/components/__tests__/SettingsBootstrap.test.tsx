// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';

const { get } = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('@/api/axios', () => ({ default: { get, post: vi.fn() } }));

import { SettingsBootstrap } from '../SettingsBootstrap';

const show = () => render(<SettingsBootstrap><p>the app</p></SettingsBootstrap>);

describe('the check of the Settings at the start', () => {
  beforeEach(() => { get.mockReset(); });

  it.each([
    ['no answer', () => Promise.reject(new Error('timeout of 30000ms exceeded'))],
    ['a server error', () => Promise.resolve({ status: 502, data: '' })],
  ])('on %s it says the server is not answering and offers to try again, not to replace the Settings', async (_name, answer) => {
    get.mockImplementationOnce(answer).mockResolvedValue({ status: 200, data: { data: { healthy: true } } });
    show();
    await screen.findByText('The server is not answering');
    expect(screen.queryByText(/Settings Required|Fix from/)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await screen.findByText('the app');
  });

  it('offers the repair when the server says a Setting is missing', async () => {
    get.mockResolvedValue({ status: 200, data: { data: { healthy: false, total: 3, summary: '1 missing', corrupt: [], missing: [{ type: 'wc:system', description: 'theme' }] } } });
    show();
    await screen.findByText('Settings Required');
    expect(screen.getByRole('button', { name: 'Fix from WC_HQ' })).toBeTruthy();
  });
});
