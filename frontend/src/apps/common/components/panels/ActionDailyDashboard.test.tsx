// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';

const { getRecords } = vi.hoisted(() => ({ getRecords: vi.fn() }));
vi.mock('@/api/wcapi', async (original) => ({ ...(await original<object>()), getRecords }));
vi.mock('./DbColumns', () => ({ DbColumns: () => null }));
vi.mock('@/components/common/ValueLabel', () => ({ default: () => null }));

import ActionDailyDashboard from './ActionDailyDashboard';

const refused = { response: { status: 400, data: { message: 'That filter was refused.' } } };

describe('the daily action page', () => {
  beforeEach(() => { getRecords.mockReset(); });

  it("asks for the day in the server's own dates: epoch milliseconds, the reader's midnight to midnight", async () => {
    getRecords.mockImplementation(async (model: string) => ({ results: model === 'contact' ? [{ id: 7, name_first: 'Kim' }] : [{ id: 1, action: 'Call' }] }));
    render(<ActionDailyDashboard defaultDate="2026-12-26" />);
    await screen.findByText('1 actions');
    const asked = getRecords.mock.calls.find(([model]) => model === 'action')![1];
    expect(asked).toEqual({ contact_id: 7, dt_created__gte: new Date(2026, 11, 26).getTime(),
      dt_created__lte: new Date(2026, 11, 27).getTime() - 1 });
  });

  it('says a refusal, and does not say 0 actions', async () => {
    getRecords.mockImplementation(async (model: string) => { if (model === 'contact') return { results: [{ id: 7 }] }; throw refused; });
    render(<ActionDailyDashboard defaultDate="2026-12-26" />);
    expect((await screen.findByRole('alert')).textContent).toBe('That filter was refused.');
    await waitFor(() => expect(screen.queryByText(/actions$/)).toBeNull());
  });
});
