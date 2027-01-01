/** Typing reaches only the window in front. After "+ Add" on a record's own page the new record opened over it and the
 *  keyboard still typed into the hidden record: a project was renamed that way (live walk 2027-01-01). jsdom marks an
 *  inert element but still lets it be focused, so what is checked here is the mark and where the keyboard went. */
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useEffect, useRef } from 'react';

vi.mock('@/store/hooks', () => ({ useAppSelector: (f: any) => f({ loading: { isApiLoading: false } }) }));
import MacWindowChrome from '../MacWindowChrome';
import { WindowManagerProvider, useWindowManager } from '@/context/WindowManagerContext';

let manager: ReturnType<typeof useWindowManager>;
function Page({ name, takesFocus }: { name: string; takesFocus: boolean }) {
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => { if (takesFocus) ref.current?.focus(); }, [takesFocus]);
  return <input ref={ref} aria-label={name} />;
}
function Windows({ focusing = '' }: { focusing?: string }) {
  manager = useWindowManager();
  return <><button>side menu</button>{manager.windows.map((w) => (
    <MacWindowChrome key={w.openedAt} path={w.path} title={w.title} x={w.x} y={w.y} maximized={w.maximized} isActive={w.path === manager.activePath}>
      <Page name={w.path} takesFocus={focusing === w.path} />
    </MacWindowChrome>))}</>;
}
const open = (path: string, maximized = true) => act(() => manager.ensureWindow(path, path, { maximized }));
const field = (name: string) => screen.getByLabelText(name) as HTMLInputElement;
const contentOf = (name: string) => field(name).parentElement as HTMLElement;
const show = (focusing?: string) => render(<WindowManagerProvider><Windows focusing={focusing} /></WindowManagerProvider>);

beforeEach(() => { Element.prototype.scrollTo ??= () => undefined; });
afterEach(cleanup);

it('a window opened over the one being typed in takes the keyboard, and the one behind takes no key', () => {
  show();
  open('/project/5');
  act(() => field('/project/5').focus());
  fireEvent.change(field('/project/5'), { target: { value: 'typed' } });
  open('/project/6');
  expect(contentOf('/project/5').hasAttribute('inert')).toBe(true);
  expect(contentOf('/project/6').hasAttribute('inert')).toBe(false);
  expect(document.activeElement).toBe(contentOf('/project/6'));
  expect(field('/project/5').value).toBe('typed');           // what was typed there is kept
  act(() => manager.closeWindow('/project/6'));              // and closing the new one gives it back
  expect(contentOf('/project/5').hasAttribute('inert')).toBe(false);
});

it('a field the new window focuses itself keeps the keyboard, and so does the side menu', () => {
  show('/project/6');
  open('/project/5');
  act(() => field('/project/5').focus());
  open('/project/6');
  expect(document.activeElement).toBe(field('/project/6'));
  act(() => screen.getByText('side menu').focus());
  open('/project/7');
  expect(document.activeElement).toBe(screen.getByText('side menu'));
});

it('a press on a smaller window behind still brings it to the front', () => {
  show();
  open('/a', false);
  open('/b', false);
  fireEvent.mouseDown(contentOf('/a').parentElement as HTMLElement);
  expect(contentOf('/a').hasAttribute('inert')).toBe(false);
  expect(contentOf('/b').hasAttribute('inert')).toBe(true);
});
