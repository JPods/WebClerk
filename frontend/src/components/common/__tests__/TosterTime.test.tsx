/** Each Undo offer stays its full time. One made soon after another went when the first's time was up (live test
 *  2027-01-01). One toast is shown at a time: the second takes the first's place, and the first's edits are let go. */
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { Provider } from 'react-redux';
import { configureStore } from '@reduxjs/toolkit';
import toastReducer, { showToast } from '@/store/slices/toastSlice';
import { registerToastAction, runToastAction } from '@/utils/toastActions';
import Toster from '../Toster';

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { cleanup(); vi.useRealTimers(); });

const pass = (ms: number) => act(() => { vi.advanceTimersByTime(ms); });
const start = () => {
  const store = configureStore({ reducer: { toast: toastReducer } });
  render(<Provider store={store}><Toster /></Provider>);
  return (message: string, run: () => void) => {
    const id = registerToastAction(run);
    act(() => { store.dispatch(showToast({ message, type: 'warning', duration: 8000, action: { id, label: 'Undo' } })); });
    return id;
  };
};

it('a second offer soon after the first stays its own 8 seconds', () => {
  const offer = start();
  offer('first', () => undefined);
  pass(5000);
  offer('second', () => undefined);
  pass(7900);
  expect(screen.queryByText('second')).toBeTruthy();
  pass(200);
  expect(screen.queryByText('second')).toBeNull();
});

it('the second takes the first\'s place: only its own edits can be put back', () => {
  const offer = start();
  const first = vi.fn(); const second = vi.fn();
  const was = offer('first', first);
  offer('second', second);
  expect(screen.queryByText('first')).toBeNull();
  runToastAction(was);
  fireEvent.click(screen.getByText('Undo'));
  expect([first.mock.calls.length, second.mock.calls.length]).toEqual([0, 1]);
});
