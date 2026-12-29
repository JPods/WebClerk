// @vitest-environment jsdom
// The server alone says who may save a Setting (may_edit on the record it returns). These screens
// offer a control only where it said yes; everyone else reads the values.
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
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
}));
vi.mock('@/api/axios', () => ({ default: { get: async () => ({ data: { data: { automatic_email: true, automatic_invoice_email: false } } }) }, authClient: {} }));

vi.mock('@/context/WindowManagerContext', () => ({ useWindowManager: () => ({ ensureWindow: () => {}, activateWindow: () => {} }) }));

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
    expect(await screen.findByText('Document emails are sent automatically: yes')).toBeTruthy();
    expect(screen.getByText('Invoices are sent automatically: no')).toBeTruthy();
    expect(controls()).toBe(0);
  });

  it('can be changed by a person whose save the server takes', async () => {
    allowed = true;
    show(<DefaultsConsole />);
    expect(await screen.findByLabelText('quote terms')).toBeTruthy();
    expect(await screen.findByLabelText('Send document emails automatically')).toBeTruthy();
    expect((screen.getByLabelText('Send invoices automatically too') as HTMLInputElement).checked).toBe(false);
    expect(controls()).toBe(6);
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
    fireEvent.click(await screen.findByText('LLM Config'));
    expect(screen.getByText('Add agent')).toBeTruthy();
  });

  it('shows no Run Now, which nothing answers', async () => {
    show(<AliceDashboard />);
    fireEvent.click((await screen.findAllByText('Data Quality'))[0]);
    expect(await screen.findByText('Phone Normalization')).toBeTruthy();
    expect(screen.queryAllByText('Run Now')).toHaveLength(0);
  });
});
