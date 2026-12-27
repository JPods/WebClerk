// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { Provider } from 'react-redux';
import { MemoryRouter } from 'react-router-dom';
import { configureStore } from '@reduxjs/toolkit';

const newRecord = vi.fn();
const ensureWindow = vi.fn();
const toasts: any[] = [];
vi.mock('@/api/wcapi', async (original) => ({
  ...(await original<typeof import('@/api/wcapi')>()),
  newRecord: (...a: unknown[]) => newRecord(...a),
  getRecords: async () => ({ results: [{ config: { cards: {}, dashboards: { sales: {
    label: 'Sales', cards: [], default_model: 'action', quick_adds: [
      { label: '+ Order', to: '/order?action=new', accent: 'blue' },
      { label: '+ Customer', to: '/customer?action=new', accent: 'amber' },
      { label: 'Books', to: '/period-close', accent: 'teal' }] } } } }] }),
}));
vi.mock('@/context/WindowManagerContext', () => ({ useWindowManager: () => ({ ensureWindow }) }));
vi.mock('@/pages/admin/DataBrowser', () => ({ default: () => null }));

import DDCardDashboard from '../DDCardDashboard';

const show = () => render(
  <Provider store={configureStore({ reducer: {
    auth: () => ({ user: {} }),
    toasts: (state: null = null, action: any) => { if (String(action.type).startsWith('toast')) toasts.push(action.payload); return state; },
  } })}><MemoryRouter><DDCardDashboard dashboardName="sales" /></MemoryRouter></Provider>);

describe('the dashboard\'s quick adds', () => {
  beforeEach(() => { newRecord.mockReset(); ensureWindow.mockReset(); toasts.length = 0; });

  it.each([['+ Order', 'order'], ['+ Customer', 'customer']])('%s has the server make one and opens it', async (label, model) => {
    newRecord.mockResolvedValue({ id: 77, record: {} });
    show();
    fireEvent.click(await screen.findByText(label));
    await waitFor(() => expect(ensureWindow).toHaveBeenCalledWith(`/${model}/77`, `${model} #77`));
    expect(newRecord).toHaveBeenCalledWith(model);
  });

  it('says why when the server makes none', async () => {
    newRecord.mockRejectedValue({ response: { status: 403, data: { message: 'Your role may not create order records.' } } });
    show();
    fireEvent.click(await screen.findByText('+ Order'));
    await waitFor(() => expect(toasts[0]?.message).toContain('Your role may not create order records.'));
    expect(ensureWindow).not.toHaveBeenCalled();
  });

  it('leaves another address a link', async () => {
    show();
    expect((await screen.findByText('Books')).getAttribute('href')).toBe('/period-close');
  });
});
