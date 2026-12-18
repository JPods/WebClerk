/**
 * The help dialog's three forms say "submitted" only when the server took it (Bill, 2026-12-17,
 * Q306). A failed post used to show the same success and drop what the person had typed.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';

const submitFeedback = vi.fn();
const manageAction = vi.fn();
vi.mock('@/apps/docs/models/document/services/documentApi', () => ({
  submitFeedback: (...a: any[]) => submitFeedback(...a),
}));
vi.mock('@/api/wcapi', () => ({
  manageAction: (...a: any[]) => manageAction(...a),
  getRecords: async () => ({ results: [] }),
  createRecord: async () => ({ id: 1 }),
}));
vi.mock('@/utils/supportContext', () => ({ collectSupportContext: () => ({ screen: '/x' }) }));

import GetHelpDialog from './GetHelpDialog';

const refusal = { response: { data: { message: 'Your role may not create aimessage records.' } } };
const click = async (name: string) => { await act(async () => { fireEvent.click(screen.getByRole('button', { name })); }); };
const type = (el: HTMLElement, value: string) => fireEvent.change(el, { target: { value } });
const unknownElement = async () => {
  render(<GetHelpDialog open onClose={() => {}} />);
  type(screen.getByPlaceholderText('Paste copied element here...'), '<div></div>');
  await click('Analyze');
  await screen.findByText('Unknown Element');
};
const askBox = () => screen.getByPlaceholderText('What do you need help with?') as HTMLInputElement;

beforeEach(() => { submitFeedback.mockReset(); manageAction.mockReset(); });
afterEach(cleanup);

describe('the training note', () => {
  it('shows why it was not sent and keeps the note, then sends it', async () => {
    submitFeedback.mockRejectedValueOnce(refusal).mockResolvedValueOnce({ id: 1 });
    render(<GetHelpDialog open trainingMode onClose={() => {}} />);
    const box = screen.getByPlaceholderText('what you observed...') as HTMLTextAreaElement;
    type(box, 'tn- the total is slow');
    await click('Send to Alice');
    expect((await screen.findByRole('alert')).textContent).toContain('Your role may not create aimessage records.');
    expect(box.value).toBe('tn- the total is slow');
    expect(screen.queryByText(/Training note sent/)).toBeNull();
    await click('Send to Alice');
    expect(await screen.findByText(/Training note sent/)).toBeTruthy();
  });
});

describe('the feedback form', () => {
  it('shows why it was not sent and keeps the feedback', async () => {
    submitFeedback.mockRejectedValue(refusal);
    await unknownElement();
    await click('Feedback');
    const box = screen.getByPlaceholderText(/What should we know/) as HTMLTextAreaElement;
    type(box, 'say which field');
    await click('Submit');
    expect((await screen.findByRole('alert')).textContent).toContain('Your role may not create');
    expect(box.value).toBe('say which field');
    expect(screen.queryByText(/Feedback submitted/)).toBeNull();
  });
});

describe('Ask WCHQ', () => {
  const answers = (post: () => any) => manageAction.mockImplementation(async (action: string) => {
    if (action === 'search_support_qa') return { results: [] };
    if (action === 'ask_support_qa') return { id: 41 };
    return post();
  });
  const ask = async () => {
    await unknownElement();
    type(askBox(), 'What is this?');
    await click('Search');
    await click('Ask WCHQ');
  };
  const asked = () => manageAction.mock.calls.filter(([a]) => a === 'ask_support_qa').length;

  it('posts the question it recorded', async () => {
    answers(() => ({ ok: true }));
    await ask();
    expect(await screen.findByText(/Question submitted to WCHQ/)).toBeTruthy();
    expect(manageAction).toHaveBeenCalledWith('post_qa_to_wchq', expect.objectContaining({ document_id: 41 }));
  });

  it('an ok: false answer is a failure; trying again posts the same question', async () => {
    let ok = false;
    answers(() => (ok ? { ok } : { ok, message: 'WCHQ upstream connection not configured' }));
    await ask();
    expect((await screen.findByRole('alert')).textContent).toContain('WCHQ upstream connection not configured');
    expect(askBox().value).toBe('What is this?');
    expect(screen.queryByText(/Question submitted/)).toBeNull();
    ok = true;
    await click('Ask WCHQ');
    expect(await screen.findByText(/Question submitted to WCHQ/)).toBeTruthy();
    expect(asked()).toBe(1);
  });

  it('shows the answers the search found', async () => {
    manageAction.mockResolvedValue({ results: [{ question: 'What is a pod?', answer_preview: 'A vehicle.' }] });
    await unknownElement();
    type(askBox(), 'What is this?');
    await click('Search');
    expect(await screen.findByText('What is a pod?')).toBeTruthy();
  });
});
