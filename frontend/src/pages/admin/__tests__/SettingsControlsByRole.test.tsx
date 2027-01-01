// @vitest-environment jsdom
// The server alone says who may save a Setting (may_edit on the record it returns). These screens
// offer a control only where it said yes; everyone else reads the values.
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { Provider } from 'react-redux';
import { MemoryRouter } from 'react-router';
import { configureStore } from '@reduxjs/toolkit';

const SETTINGS: Record<string, any[]> = {
  'wc:console': [{ id: 1, config: { models: ['quote'], shared: ['terms'], formatting: ['currency'] } }],
  'wc:company_profile': [{ id: 74, version: 5, config: { defaults: { formatting: { currency: 'USD' } } } }],
  'wc:model': [{ id: 50, version: 2, parent_model: 'quote', config: {
    help: { tips: [] },
    defaults: { fields: { terms: 'N30' }, formatting: {}, features: { line_contacts: true } },
    selectlists: { terms: [{ value: 'N30', label: 'Net 30' }] } } }],
  'wc:ai': [{ id: 9, ida: 'ai-alice', name: 'alice', config: { agent: 'alice' } }],
};
let allowed = false;
vi.mock('@/api/wcapi', async (original) => ({
  ...(await original<typeof import('@/api/wcapi')>()),
  getRecords: async (model: string, query: any) => ({ results: model === 'setting' ? SETTINGS[query.purpose] || [] : [] }),
  mayEditRecord: async () => allowed,
  saveRecord: saved,
}));
vi.mock('@/api/axios', () => ({ default: { get: async () => ({ data: { data: { automatic_email: { invoice: false, order: true, quote: true, cash: true } } } }) }, authClient: {} }));

vi.mock('@/context/WindowManagerContext', () => ({ useWindowManager: () => ({ ensureWindow: () => {}, activateWindow: () => {} }) }));

const saved = vi.hoisted(() => vi.fn(async () => ({})));
import DefaultsConsole from '../DefaultsConsole';
import AliceDashboard from '../AliceDashboard';

const show = (page: React.ReactElement) => render(
  <Provider store={configureStore({ reducer: { auth: () => ({ user: { email: 'pat@example.com', role: 'sales' } }) } })}>
    <MemoryRouter>{page}</MemoryRouter>
  </Provider>);
const controls = () => document.querySelectorAll('[data-wc-defaults-console] input, [data-wc-defaults-console] select, [data-wc="automatic-email"] input').length;

describe('company defaults', () => {
  beforeEach(() => { allowed = false; });

  it('are plain values for a person whose save the server refuses', async () => {
    show(<DefaultsConsole />);
    expect(await screen.findByText('Net 30')).toBeTruthy();
    expect(await screen.findByText('order, when it is made: yes')).toBeTruthy();
    expect(screen.getByText('invoice, when it is released or posted: no')).toBeTruthy();
    expect(controls()).toBe(0);
  });

  it('can be changed by a person whose save the server takes', async () => {
    allowed = true;
    show(<DefaultsConsole />);
    expect(await screen.findByLabelText('quote terms')).toBeTruthy();
    expect(await screen.findByLabelText('quote, when it is released')).toBeTruthy();
    expect((screen.getByLabelText('invoice, when it is released or posted') as HTMLInputElement).checked).toBe(false);
    expect(controls()).toBe(8);
    fireEvent.click(screen.getByLabelText('invoice, when it is released or posted'));
    await waitFor(() => expect(saved).toHaveBeenCalledWith('setting', expect.objectContaining({ config: { email: { automatic: { invoice: true } } } })));
  });
});

describe('the Alice page', () => {
  beforeEach(() => { allowed = false; });

  it('offers no agent settings where the server refuses the save', async () => {
    show(<AliceDashboard />);
    await screen.findAllByText('Data Quality');
    expect(screen.queryByText('LLM Config')).toBeNull();
    expect(screen.queryByText('AI Agents')).toBeNull();
  });

  it('offers them where the server takes it', async () => {
    allowed = true;
    show(<AliceDashboard />);
    fireEvent.click((await screen.findAllByText('LLM Config'))[0]);
    expect(screen.getByText('Add agent')).toBeTruthy();
  });

  it('shows no Run Now, which nothing answers', async () => {
    show(<AliceDashboard />);
    fireEvent.click((await screen.findAllByText('Data Quality'))[0]);
    expect(await screen.findByText('Phone Normalization')).toBeTruthy();
    expect(screen.queryAllByText('Run Now')).toHaveLength(0);
  });
});
