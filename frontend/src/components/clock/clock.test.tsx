/** The clock's screens: one store, every button reads it, and the server's questions are asked. */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

const post = vi.fn();
vi.mock('@/api/axios', () => ({ default: { post: (...a: any[]) => post(...a) } }));
vi.mock('@/store/hooks', () => ({ useAppSelector: (pick: any) => pick({ auth: { user: { id: 8 } } }) }));
vi.mock('@/utils/contactUI', () => ({ getUI: (_p: string, d: any) => d, setUI: vi.fn() }));

import ClockButton from './ClockButton';
import RunningClocks from './RunningClocks';
import ActionTime from './ActionTime';
import { resetClocks, showElapsed, toLocalInput } from './clock';

const HOUR = 3600000;
const answer = (result: any) => ({ data: { data: { result } } });
const refuse = (code: string, message: string, details: any = {}) =>
  Promise.reject({ response: { status: 409, data: { message, error: { code, message, details } } } });
const running = (id: number, action: string) => ({ action_id: id, action, id: `s${id}`, dt_in: Date.now() - HOUR, reason: '', order: '', company: '' });
let answers: Record<string, (body: any) => any>;

beforeEach(() => {
  resetClocks(); post.mockReset();
  answers = { '/wcapi/contact/8/clocks/': () => answer({ running: [], now: Date.now() }) };
  post.mockImplementation((url: string, body: any) => {
    if (!answers[url]) throw new Error(`no answer for ${url}`);
    return Promise.resolve().then(() => answers[url](body));
  });
});
afterEach(cleanup);
const show = (ui: React.ReactNode) => render(<MemoryRouter>{ui}<RunningClocks /></MemoryRouter>);
const sentTo = (url: string) => post.mock.calls.filter(([u]) => u === url).map(([, b]) => b);

describe('the clock', () => {
  it('says elapsed time as a person does', () => {
    expect([45000, 12 * 60000, 3 * HOUR + 5 * 60000].map(showElapsed)).toEqual(['45s', '12m', '3h 05m']);
  });

  it('starts from a button, shows the floating window, and stops from there', async () => {
    answers['/wcapi/action/5/clock_in/'] = () => answer({ running: [running(5, 'Survey')], times: { entries: [] } });
    answers['/wcapi/action/5/clock_out/'] = () => answer({ running: [], times: { entries: [] } });
    show(<ClockButton actionId={5} />);
    expect(document.querySelector('[data-wc="running-clocks"]')).toBeNull();
    fireEvent.click(await screen.findByText('Clock In'));
    expect((await screen.findByText('1 clock running')).textContent).toContain('1 clock running');
    expect(document.querySelector('[data-wc="clock-button"]')?.textContent).toContain('Stop');
    fireEvent.click(screen.getByText('Stop'));
    await waitFor(() => expect(document.querySelector('[data-wc="running-clocks"]')).toBeNull());
    expect(sentTo('/wcapi/action/5/clock_out/')).toEqual([{ span: 's5' }]);
    expect(screen.getByText('Clock In')).toBeTruthy();
  });

  it('asks about a clock already running: stop it, keep both, or cancel', async () => {
    answers['/wcapi/action/6/clock_in/'] = (body) => (body.running
      ? answer({ running: [running(5, 'Survey'), running(6, 'Draw')], times: { entries: [] } })
      : refuse('clock_running', 'You are timing "Survey".', { running: [running(5, 'Survey')] }));
    show(<ClockButton actionId={6} />);
    fireEvent.click(screen.getByText('Clock In'));
    await screen.findByText('You are already timing:');
    fireEvent.click(screen.getByText('Cancel'));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(sentTo('/wcapi/action/6/clock_in/')).toEqual([{}]);
    fireEvent.click(screen.getByText('Clock In'));
    fireEvent.click(await screen.findByText('Keep both running'));
    await screen.findByText('2 clocks running');
    expect(sentTo('/wcapi/action/6/clock_in/').slice(-1)[0]).toEqual({ running: 'keep' });
  });

  it('asks when the work stopped for a clock left on', async () => {
    const dtIn = Date.now() - 120 * HOUR;
    answers['/wcapi/contact/8/clocks/'] = () => answer({ running: [{ ...running(5, 'Survey'), dt_in: dtIn }] });
    answers['/wcapi/action/5/clock_out/'] = (body) => (body.dt_out ? answer({ running: [], times: { entries: [] } })
      : refuse('clock_too_long', 'Enter when the work really stopped.', { action_id: 5, id: 's5', dt_in: dtIn }));
    show(null);
    fireEvent.click(await screen.findByText('Stop'));
    const save = await screen.findByText('Save the stop') as HTMLButtonElement;
    const shown = (name: string) => document.querySelector(`[data-wc="clock-${name}"]`)!.textContent;
    expect(shown('started')).toContain(new Date(dtIn).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' }));
    expect(shown('until-now')).toBe('120h 00m');
    expect(shown('hours')).toBe('120h 00m');                  // the stop starts at now: no guess to save by mistake
    expect(save.disabled).toBe(true);
    const field = screen.getByLabelText('The work stopped:') as HTMLInputElement;
    fireEvent.change(field, { target: { value: toLocalInput(dtIn + 2.5 * HOUR) } });
    expect(shown('hours')).toBe('2h 30m');
    fireEvent.change(field, { target: { value: toLocalInput(dtIn - HOUR) } });
    expect(save.disabled).toBe(true);                         // a stop before the start
    fireEvent.change(field, { target: { value: toLocalInput(dtIn + HOUR) } });
    fireEvent.click(save);
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    const sent = sentTo('/wcapi/action/5/clock_out/').slice(-1)[0];
    expect(sent.span).toBe('s5');
    expect(Math.abs(sent.dt_out - (dtIn + HOUR))).toBeLessThan(60000);
  });

  it('says why when the server does not save', async () => {
    answers['/wcapi/action/5/clock_in/'] = () => refuse('edit_not_permitted', 'Your role may not change action records.');
    show(<ClockButton actionId={5} />);
    fireEvent.click(screen.getByText('Clock In'));
    expect((await screen.findByRole('alert')).textContent).toContain('Your role may not change');
  });

  it('adds past time, and shows what the server kept', async () => {
    answers['/wcapi/action/5/clock_change/'] = (b) => answer({ running: [], times: { total_elapsed_ms: HOUR, entries: [
      { id: 'n', dt_in: b.dt_in, dt_out: b.dt_out, elapsed_ms: b.dt_out - b.dt_in, reason: b.reason }] } });
    show(<ActionTime actionId={5} times={{ entries: [] }} />);
    fireEvent.click(screen.getByText('+ Add time'));
    fireEvent.change(screen.getByLabelText('Reason'), { target: { value: 'Walked the bank' } });
    await act(async () => { fireEvent.click(screen.getByText('Save time')); });
    expect(await screen.findByText('Walked the bank')).toBeTruthy();
    expect(screen.getByText('1h 00m')).toBeTruthy();
    const [sent] = sentTo('/wcapi/action/5/clock_change/');
    expect(sent.dt_out - sent.dt_in).toBe(HOUR);
  });

  it('a span on a week sheet offers its reason and not its times', () => {
    show(<ActionTime actionId={5} times={{ entries: [{ id: 'x', dt_in: 1, dt_out: HOUR, elapsed_ms: HOUR, linked: { time_sheet: 2 } }] }} />);
    expect(screen.getByText('on the week sheet')).toBeTruthy();
    expect(screen.queryByTitle('Take this time off the action')).toBeNull();
    fireEvent.click(screen.getByText('Change'));
    expect(document.querySelectorAll('input[type="datetime-local"]').length).toBe(0);
    expect(screen.getByLabelText('Reason')).toBeTruthy();
  });
});
