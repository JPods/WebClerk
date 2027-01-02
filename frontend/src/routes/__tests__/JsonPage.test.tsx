/** /json-tree: a tab under the WebClerk title bar for staff (Bill, 2027-01-01), the page alone for anyone else. The
 *  router, the store, the side menu and the api client are the real ones; the server's answers are stood in for. */
import { readFileSync } from 'node:fs';
import { StrictMode } from 'react';
import { Provider } from 'react-redux';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';

vi.mock('@/layout/Backdrop', () => ({ default: () => null }));
vi.mock('react-router-dom', () => import('react-router'));        // one router, as the browser has
vi.mock('@/icons', () => ({ GridIcon: () => null, EyeIcon: () => null, EyeCloseIcon: () => null }));
vi.mock('@/components/common/DemoEmail', () => ({ DemoEmailButton: () => null, DemoEmailPanel: () => null }));
vi.mock('@/components/common/UnsentEmails', () => ({ UnsentEmailsButton: () => null, UnsentEmailsPanel: () => null }));
vi.mock('@/components/common/HelpMenu', () => ({ default: () => null }));
vi.mock('@/components/header/TaskManagerIndicator', () => ({ default: () => null }));
vi.mock('@/components/DataSetBadge', () => ({ DataSetBadge: () => <p>the floating badge</p> }));
vi.mock('@/pages/admin/DataBrowser', () => ({ default: () => <p>a list</p> }));
vi.mock('@/pages/Dashboard/DDCardDashboard', () => ({ default: () => <p>the dashboard</p> }));

import { store } from '@/store';
import { clearUser, setLoading, setUser } from '@/store/slices/authSlice';
import { apiClient, authClient, resetClientState } from '@/api/axios';
import { WindowManagerProvider, useWindowManager } from '@/context/WindowManagerContext';
import { AppWrapper } from '@/components/common/PageMeta';
import Router from '../Router';

const person = (id: number, role = 'admin', is_portal = false) => ({ id, email: `${id}@x.test`, name_first: `n${id}`, role, roles: [role], is_staff: !is_portal, is_portal });
const definition = (model: string) => ({ model, label: model, example: { totals: { total: 0, tax: 0 }, refs: { links: {} }, parts: [{ unit: 0 }] }, undefined: ['events'], withheld: 0, columns: [],
  help: { totals: 'What the document adds up to', events: 'What happened to it' },
  schema: { totals: { type: 'object', properties: { total: { type: 'number', description: `what the ${model} comes to` }, tax: { type: 'number' } } },
    refs: { type: 'object', description: 'the class speaking', properties: { links: { type: 'object' } } },
    parts: { type: 'array', items: { $ref: '#/$defs/Part' }, $defs: { Part: { type: 'object', description: 'the class speaking', properties: { unit: { type: 'number', description: 'Price of one unit.' } } } } } } });
/** As Postgres hands JSON back: its own key order, and a key no definition names. */
const ORDERS: Record<string, any> = {
  168: { id: 168, ida: 'SO-168', attention: 'Dana Conrad', dt_created: Date.UTC(2026, 11, 30, 18), status: 'open', events: [], refs: { links: {} }, parts: [{ unit: 5 }, { unit: 6 }], totals: { tax: 7, old: 'left over', total: 107 } },
  12: { id: 12, ida: 'SO-12', attention: 'Dana Conrad', dt_created: Date.UTC(2026, 10, 2, 18), status: 'open', events: [], refs: { links: {} }, totals: { tax: 1, total: 11 } },
};
/** As the server finds them: an id by id__in alone, a word in the ida or the name, else the newest. */
const found = ({ keyword, ...asks }: { id__in?: string; keyword?: string }) => {
  if (asks.id__in) return ORDERS[asks.id__in] ? [ORDERS[asks.id__in]] : [];
  return keyword ? Object.values(ORDERS).filter((o) => `${o.ida} ${o.attention}`.toLowerCase().includes(keyword.toLowerCase())) : [ORDERS[168]];
};
const asked: { method: string; url: string; params: any }[] = [];
let refusal: { status: number; message: string } | null;
const server = async (config: any) => {
  const url = String(config.url);
  asked.push({ method: String(config.method).toLowerCase(), url, params: config.params });
  const answer = (data: unknown) => ({ status: 200, statusText: '', data: { data }, headers: {}, config });
  if (url.includes('_model_list')) return answer({ model_names: ['contact', 'order', 'order_line', 'term'] });
  if (url.includes('_model_json')) return answer(definition(config.params.model));
  const one = /\/wcapi\/order\/(\d+)\/$/.exec(url);
  if (one && refusal) throw Object.assign(new Error('refused'), { isAxiosError: true, config, response: { status: refusal.status, data: { message: refusal.message }, headers: {}, config } });
  if (one) return answer({ record: ORDERS[one[1]], may_edit: true });
  if (url.endsWith('/wcapi/order/')) return answer({ results: found(config.params) });
  return answer({ results: [] });
};
apiClient.defaults.adapter = server;
authClient.defaults.adapter = server;

let manager: ReturnType<typeof useWindowManager>;
const Manager = () => { manager = useWindowManager(); return null; };
const App = () => <StrictMode><AppWrapper><Provider store={store}><WindowManagerProvider><Manager /><Router /></WindowManagerProvider></Provider></AppWrapper></StrictMode>;
const at = (path: string) => window.history.replaceState(null, '', path);
const signedIn = (who: ReturnType<typeof person>) => act(() => { store.dispatch(setUser(who as never)); store.dispatch(setLoading(false)); });
const signedOut = () => act(() => { store.dispatch(clearUser()); store.dispatch(setLoading(false)); });
const editor = () => screen.findByPlaceholderText(/Paste JSON here/) as Promise<HTMLTextAreaElement>;
const titleBar = () => document.querySelector('[data-wc="mac-top-bar"]');

beforeEach(() => { act(() => { store.dispatch(clearUser()); store.dispatch(setLoading(true)); }); asked.length = 0; refusal = null; });
afterEach(cleanup);

it('staff get it under the title bar, with the side menu, one tab, and the floating buttons', async () => {
  signedIn(person(5)); at('/json-tree');
  render(<App />);
  await editor();
  expect(titleBar()).not.toBeNull();
  expect(document.querySelector('[data-zone^="NavBar"]')).not.toBeNull();
  expect(manager.windows.map((w) => [w.path, w.title])).toEqual([['/json-tree', 'JSON']]);
  expect(screen.getByText('the floating badge')).toBeTruthy();
});

it('JSON in the side menu opens it as a tab; the text survives another tab; the x closes it', async () => {
  signedIn(person(5)); at('/dashboard');
  render(<App />);
  await screen.findByText('the dashboard');
  const menu = () => [...document.querySelectorAll('.sidebar-item')].find((b) => b.textContent === 'JSON')!;
  fireEvent.click(menu());
  fireEvent.change(await editor(), { target: { value: '{"mine": 1}' } });
  expect(window.location.pathname).toBe('/json-tree');
  act(() => manager.activateWindow('/dashboard'));
  expect(manager.activePath).toBe('/dashboard');
  fireEvent.click(menu());
  expect(manager.activePath).toBe('/json-tree');
  expect((await editor()).value).toBe('{"mine": 1}');
  expect(manager.windows).toHaveLength(2);
  fireEvent.click(screen.getByTitle('/json-tree').parentElement!.querySelector('[title="Close"]')!);
  expect(manager.windows.map((w) => w.path)).toEqual(['/dashboard']);
});

it('JSON handed over in the address leaves the tab at its own address', async () => {
  signedIn(person(5)); at('/json-tree?json=%7B%22sent%22%3A1%7D');
  render(<App />);
  await waitFor(async () => expect((await editor()).value).toContain('sent'));
  expect(manager.windows.map((w) => w.path)).toEqual(['/json-tree']);
});

it.each(['/json-tree', '/json-tree/'])('a visitor gets %s alone, is not sent to login, and asks the server nothing', async (path) => {
  signedOut(); at(path);
  render(<App />);
  await editor();
  expect(titleBar()).toBeNull();
  expect(screen.queryByText('the floating badge')).toBeNull();
  expect(screen.queryByText(/^Model/)).toBeNull();
  expect(window.location.pathname).toBe(path);
  expect(asked).toEqual([]);
});

it('a customer login gets it alone, with no model list', async () => {
  signedIn(person(8, 'customer', true)); at('/json-tree');
  render(<App />);
  await editor();
  expect(titleBar()).toBeNull();
  expect(screen.queryByText(/^Model/)).toBeNull();
});

it('while the session is restored neither the public page nor the login shows, then the tab', async () => {
  at('/json-tree');
  render(<App />);
  await act(async () => { await new Promise((r) => setTimeout(r, 30)); });
  expect(screen.queryByPlaceholderText(/Paste JSON here/)).toBeNull();
  expect(window.location.pathname).toBe('/json-tree');
  signedIn(person(5));
  await editor();
  expect(titleBar()).not.toBeNull();
});

it.each([['staff', person(5)], ['a customer', person(8, 'customer', true)]])('what %s typed is gone once the session ends', async (_who, who) => {
  signedIn(who); at('/json-tree');
  render(<App />);
  fireEvent.change(await editor(), { target: { value: '{"private": 1}' } });
  act(() => resetClientState());
  expect((await editor()).value).not.toContain('private');
  expect(titleBar()).toBeNull();
});

// ── A model beside a record (Bill, 2027-01-01) ──
const side = (name: RegExp) => screen.findByRole('region', { name });
const keys = (el: HTMLElement) => [...el.querySelectorAll('.jt-tree-body span')].map((n) => n.textContent!).filter((t) => /^(totals|total|tax|old|refs|links|events)$/.test(t));
const pick = async (name: string) => {
  fireEvent.click(await screen.findByText(/^Model(\.\.\.|:)/));
  const box = await screen.findByLabelText('Model');
  fireEvent.change(box, { target: { value: name } });
  fireEvent.keyDown(box, { key: 'Enter' });
};
const here = () => window.location.pathname + window.location.search;
const open = async (path: string) => { signedIn(person(5)); at(path); render(<App />); };

it('choosing a model shows its definition on the left and its newest record on the right, keys in the same order', async () => {
  await open('/json-tree');
  await editor();
  await pick('ord');
  const right = await side(/^SO-168, Dana Conrad \(id 168\)$/);
  const left = await side(/^order — example/);
  expect(keys(left)).toEqual(['totals', 'refs']);                         // both start closed
  expect(keys(right)).toEqual(['totals', 'refs', 'events']);
  fireEvent.click(within(left).getByText('Expand'));                      // and open together
  expect(keys(left)).toEqual(['totals', 'total', 'tax', 'refs', 'links']);
  expect(keys(right)).toEqual(['totals', 'total', 'tax', 'old', 'refs', 'links', 'events']);
  expect(right.textContent).toContain('107');
  const names = (el: HTMLElement) => { const d = el.querySelector('details')!; return [d.open, d.querySelector('summary')!.textContent, d.lastChild!.textContent]; };
  expect(names(right)).toEqual([false, 'Not in the definition: 1', 'totals.old']);
  expect(names(left)).toEqual([false, 'No definition: 1', 'events']);
  expect(asked.find((a) => a.url.endsWith('/wcapi/order/'))!.params).toMatchObject({ ordering: '-id', limit: 1 });
  expect(asked.filter((a) => a.url.endsWith('/order/168/'))).toHaveLength(1);
  expect(here()).toBe('/json-tree?model=order&id=168');
  expect(manager.windows.map((w) => w.path)).toEqual(['/json-tree?model=order&id=168']);
  fireEvent.click(screen.getByText('Schema'));
  const schema = await side(/^order — schema/);
  fireEvent.click(within(schema).getByText('Expand'));
  expect(schema.textContent).toContain('what the order comes to');
});

it('the list filters by what a name begins with', async () => {
  await open('/json-tree');
  fireEvent.click(await screen.findByText('Model...'));
  fireEvent.change(await screen.findByLabelText('Model'), { target: { value: 'order' } });
  expect([...document.querySelectorAll('.db-model-picker-item')].map((n) => n.textContent)).toEqual(['order', 'order_line']);
});

it('the address restores the model and the record; another is chosen by search, and nothing can be added', async () => {
  await open('/json-tree?model=order&id=12');
  await side(/^SO-12, Dana Conrad \(id 12\)$/);
  expect(asked.some((a) => a.url.endsWith('/wcapi/order/'))).toBe(false);
  cleanup();
  await open('/json-tree?model=order&id=168');
  await side(/^SO-168, /);
  fireEvent.change(screen.getByPlaceholderText('search order...'), { target: { value: 'SO-12' } });
  await side(/^SO-168, /);                                          // still shown while the other is looked for
  const option = await screen.findByText('SO-12, Dana Conrad', { selector: '.db-lookup-name' });
  expect(screen.queryByText(/^\+ Add/)).toBeNull();
  fireEvent.click(option);
  await side(/^SO-12, Dana Conrad \(id 12\)$/);
  expect(here()).toBe('/json-tree?model=order&id=12');
});

it('a refused record says why on the right, and the definition stays on the left', async () => {
  refusal = { status: 403, message: 'Your role does not view order records.' };
  await open('/json-tree?model=order&id=168');
  expect((await screen.findByRole('alert')).textContent).toContain('Your role does not view order records.');
  expect(keys(await side(/^order — example/))).toContain('totals');
});

it('a model with no records says so', async () => {
  await open('/json-tree?model=term');
  expect(await screen.findByText('There are no term records.')).toBeTruthy();
  expect(keys(await side(/^term — example/))).toContain('totals');
});

it('both sides are read only: no editing, and only reads are sent', async () => {
  await open('/json-tree?model=order&id=168');
  const right = await side(/^SO-168, /);
  await side(/^order — example/);
  for (const name of ['+', '✕']) expect(screen.queryByRole('button', { name })).toBeNull();
  expect(screen.queryByText(/Drop a .json file/)).toBeNull();
  fireEvent.click(within(right).getByText('Expand'));
  fireEvent.click(within(right).getByTitle('107'));
  fireEvent.mouseEnter(within(right).getByTitle('107').parentElement!);
  expect(right.querySelector('input, textarea, [title="Remove"], [title="Add key"]')).toBeNull();
  const write = vi.fn(); Object.assign(navigator, { clipboard: { writeText: write } });
  fireEvent.click(within(right).getByText('Copy'));
  expect(JSON.parse(write.mock.calls[0][0]).totals.total).toBe(107);
  expect(asked.filter((a) => a.url.includes('/order')).map((a) => a.method)).toEqual(['get']);
});

it('the toolbar stays with a model: Copy and Save take the record, and the editor\'s own buttons wait for the editor', async () => {
  await open('/json-tree');
  await editor();
  const bar = () => screen.getByRole('toolbar', { name: 'JSON' });
  const names = () => within(bar()).getAllByRole('button').map((b) => b.textContent);
  const buttons = ['Format', 'Minify', 'Validate', 'Copy', 'Clear', 'Sample', 'Save'];
  const off = () => (within(bar()).getAllByRole('button') as HTMLButtonElement[]).filter((b) => b.disabled).map((b) => b.textContent);
  expect(names()).toEqual([...buttons, 'Model...']);
  expect(off()).toEqual([]);
  await pick('ord');
  await side(/^SO-168, /);
  expect(titleBar()).not.toBeNull();
  expect(names()).toEqual([...buttons, 'Model: order']);
  await waitFor(() => expect(off()).toEqual(['Format', 'Minify', 'Validate', 'Clear', 'Sample']));
  const write = vi.fn(); Object.assign(navigator, { clipboard: { writeText: write } });
  fireEvent.click(within(bar()).getByText('Copy'));
  expect(JSON.parse(write.mock.calls[0][0]).totals.total).toBe(107);
  const files: string[] = [];
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) { files.push(this.download); });
  Object.assign(URL, { createObjectURL: () => 'blob:x', revokeObjectURL: () => {} });
  fireEvent.click(within(bar()).getByText('Save'));
  click.mockRestore();
  expect(files).toEqual(['order-SO-168.json']);
  expect(asked.filter((a) => a.url.includes('/order')).every((a) => a.method === 'get')).toBe(true);
  fireEvent.click(screen.getByText('No model'));
  await editor();
  expect(off()).toEqual([]);
});

it('going back to no model shows the text that was typed', async () => {
  await open('/json-tree');
  fireEvent.change(await editor(), { target: { value: '{"half typed": ' } });
  await pick('ord');
  await side(/^SO-168, /);
  fireEvent.click(screen.getByText('No model'));
  expect((await editor()).value).toBe('{"half typed": ');
  expect(here()).toBe('/json-tree');
});

it('a record\'s values are gone when the session ends, and were never kept in the browser', async () => {
  const kept = vi.spyOn(Storage.prototype, 'setItem');
  await open('/json-tree?model=order&id=168');
  await side(/^SO-168, /);
  act(() => resetClientState());
  await editor();
  expect(document.body.textContent).not.toContain('107');
  expect(document.body.textContent).not.toContain('SO-168');
  const stored = [...kept.mock.calls, ...vi.mocked(window.localStorage.setItem).mock.calls].map((c) => String(c[1])).join(' ');
  expect(stored).not.toContain('SO-168');
  kept.mockRestore();
});

it('a visitor with a link to a record gets the editor and asks for nothing', async () => {
  signedOut(); at('/json-tree?model=order&id=168');
  render(<App />);
  await editor();
  expect(screen.queryByText('No model')).toBeNull();
  expect(asked).toEqual([]);
});

it('/json-schema is gone: a visitor is asked to sign in, as at any address', async () => {
  signedOut(); at('/json-schema');
  render(<App />);
  await waitFor(() => expect(window.location.pathname).toBe('/login'));
});

it('a field opens and closes on both sides; another record keeps it open, another model starts closed', async () => {
  await open('/json-tree?model=order&id=168');
  const right = await side(/^SO-168, /);
  const left = await side(/^order — example/);
  const chevron = (el: HTMLElement, name: string) => within(el).getByText(name).parentElement!.querySelector('button')!;
  fireEvent.click(chevron(right, 'totals'));
  expect(keys(left)).toEqual(['totals', 'total', 'tax', 'refs']);
  expect(keys(right)).toEqual(['totals', 'total', 'tax', 'old', 'refs', 'events']);
  act(() => manager.ensureWindow('/json-tree?model=order&id=12', 'JSON'));
  expect(keys(await side(/^SO-12, /))).toContain('total');
  fireEvent.click(chevron(left, 'totals'));
  expect(keys(await side(/^SO-12, /))).toEqual(['totals', 'refs', 'events']);
  fireEvent.click(chevron(left, 'totals'));
  await pick('term');
  expect(keys(await side(/^term — example/))).toEqual(['totals', 'refs']);
});

// ── What a field is, on Shift+hover (Q939) ──
const LONG = 'what the order comes to';
const hover = (el: Element, shiftKey = true) => {
  fireEvent.keyUp(document, { key: 'Shift' });                            // the last one closes
  fireEvent.mouseMove(el, { shiftKey });
  return document.querySelector('.zone-tooltip-help')?.textContent ?? null;
};
const name = (el: HTMLElement, text: string, nth = 0) => [...el.querySelectorAll('.jt-tree-body .json-tree-rows span')].filter((n) => n.textContent === text)[nth];

it('Shift+hover on a name says what the field is, on both sides and in the Schema, inside a list too', async () => {
  await open('/json-tree?model=order&id=168');
  const right = await side(/^SO-168, /);
  const left = await side(/^order — example/);
  fireEvent.click(within(left).getByText('Expand'));
  for (const where of [left, right]) {
    expect(hover(name(where, 'total'))).toBe(LONG);
    expect(hover(name(where, 'totals'))).toBe('What the document adds up to');
  }
  expect(hover(name(right, 'events'))).toBe('What happened to it');         // no definition, and the model still says
  fireEvent.click(within(right).getByText('Expand'));
  expect(hover(name(left, 'unit'))).toBe('Price of one unit.');
  expect(hover(name(right, 'unit', 1))).toBe('Price of one unit.');         // the list's second entry
  expect(hover(name(right, 'total'), false)).toBeNull();                    // without Shift, nothing
  fireEvent.click(screen.getByText('Schema'));
  const schema = await side(/^order — schema/);
  fireEvent.click(within(schema).getByText('Expand'));
  expect(hover(name(schema, 'total'))).toBe(LONG);
  expect(hover(name(schema, 'unit'))).toBe('Price of one unit.');
  expect(hover(name(schema, 'totals'))).toBe('What the document adds up to');
});

it('a field with no explanation shows none, and neither does what its class says of itself', async () => {
  await open('/json-tree?model=order&id=168');
  const right = await side(/^SO-168, /);
  await side(/^order — example/);
  fireEvent.click(within(right).getByText('Expand'));
  for (const text of ['tax', 'old', 'refs', 'parts', 'links', '[0]']) {
    expect(hover(name(right, text)), text).toBeNull();
    expect(screen.queryByText('click to copy'), text).toBeNull();           // no empty box
    expect(name(right, text).hasAttribute('data-help'), text).toBe(false);
  }
  fireEvent.click(screen.getByText('Schema'));
  const schema = await side(/^order — schema/);
  fireEvent.click(within(schema).getByText('Expand'));
  for (const text of ['properties', 'type', 'description', 'Part', 'refs', 'tax']) expect(hover(name(schema, text)), text).toBeNull();
});

it('the explanation goes when Shift is let go', async () => {
  await open('/json-tree?model=order&id=168');
  const right = await side(/^SO-168, /);
  await side(/^order — example/);
  expect(hover(name(right, 'totals'))).toBe('What the document adds up to');
  fireEvent.keyUp(document, { key: 'Shift' });
  expect(document.querySelector('.zone-tooltip-help')).toBeNull();
});

it('a visitor\'s tree has no explanations', async () => {
  signedOut(); at('/json-tree?json=%7B%22totals%22%3A%7B%22total%22%3A1%7D%7D');
  render(<App />);
  await editor();
  expect(document.querySelector('[data-help], .json-tree-explained')).toBeNull();
});

it('a row of the record search leads with the ida, then the name and the date; a name, a number or the id finds it', async () => {
  await open('/json-tree?model=order&id=168');
  await side(/^SO-168, /);
  const box = screen.getByPlaceholderText('search order...') as HTMLInputElement;
  await waitFor(() => expect(box.value).toBe('SO-168, Dana Conrad'));
  const rows = async (typed: string, count: number, first: RegExp) => {
    fireEvent.change(box, { target: { value: typed } });
    await waitFor(() => {
      const options = document.querySelectorAll('.db-lookup-option');
      expect(options).toHaveLength(count);
      expect(options[0].textContent).toMatch(first);
    });
  };
  fireEvent.focus(box);
  expect(box.value).toBe('');                                             // what is typed does not land inside the old name
  fireEvent.blur(box);
  expect(box.value).toBe('SO-168, Dana Conrad');
  await rows('dana', 2, /^SO-12, Dana Conrad.*2026/);
  await rows('SO-16', 1, /^SO-168, Dana Conrad.*2026/);
  ORDERS[7] = { ...ORDERS[12], id: 7, ida: 'SO-99' };                     // no word of it holds a 7
  await rows('7', 1, /^SO-99, /);
  ORDERS[168.5] = { ...ORDERS[12], id: 900, ida: 'SO-1681' };
  await rows('168', 2, /^SO-168, /);                 // the id's record first, and once
  delete ORDERS[7]; delete ORDERS[168.5];
});

it('there is one JSON tab: the side menu returns to it as it was left, and No model shows its own text', async () => {
  await open('/json-tree');
  fireEvent.change(await editor(), { target: { value: '{"mine": 1}' } });
  await pick('ord');
  await side(/^SO-168, /);
  const menu = [...document.querySelectorAll<HTMLElement>('.sidebar-item')].find((b) => b.textContent === 'JSON')!;
  expect(menu.style.color).toBe('var(--wc-nav-text-active)');             // lit while a model is shown
  act(() => manager.ensureWindow('/dashboard', 'Dashboard'));
  await screen.findByText('the dashboard');
  fireEvent.click(menu);
  expect(manager.windows.map((w) => w.path)).toEqual(['/dashboard', '/json-tree?model=order&id=168']);
  expect(here()).toBe('/json-tree?model=order&id=168');
  fireEvent.click(screen.getByText('No model'));
  expect((await editor()).value).toBe('{"mine": 1}');
  expect(manager.windows.map((w) => w.path)).toEqual(['/dashboard', '/json-tree']);
});

it('Back shows what the address says, within the page and from another tab', async () => {
  await open('/json-tree?model=order&id=168');
  await side(/^SO-168, /);
  act(() => manager.ensureWindow('/json-tree?model=order&id=12', 'JSON'));
  await side(/^SO-12, /);
  expect(manager.windows).toHaveLength(1);
  act(() => window.history.back());
  await side(/^SO-168, /);
  expect(here()).toBe('/json-tree?model=order&id=168');
  expect(manager.windows.map((w) => w.path)).toEqual(['/json-tree?model=order&id=168']);
  act(() => manager.ensureWindow('/dashboard', 'Dashboard'));
  await screen.findByText('the dashboard');
  act(() => window.history.back());
  await waitFor(() => expect(manager.activePath).toBe('/json-tree?model=order&id=168'));
  expect(here()).toBe('/json-tree?model=order&id=168');
  expect(manager.windows).toHaveLength(2);
});

it('a side-menu click is one step of history: Back leaves the page at once, and Forward returns to the record', async () => {
  await open('/dashboard');
  await screen.findByText('the dashboard');
  const wrote = vi.spyOn(window.history, 'pushState');
  fireEvent.click([...document.querySelectorAll('.sidebar-item')].find((b) => b.textContent === 'JSON')!);
  await editor();
  expect(wrote).toHaveBeenCalledTimes(1);
  await pick('ord');
  await side(/^SO-168, /);
  act(() => window.history.back());
  await waitFor(() => expect(manager.activePath).toBe('/dashboard'));
  expect(here()).toBe('/dashboard');
  act(() => window.history.forward());                                    // Back wrote nothing over it
  await waitFor(() => expect(manager.activePath).toBe('/json-tree?model=order&id=168'));
  expect(here()).toBe('/json-tree?model=order&id=168');
  expect(wrote).toHaveBeenCalledTimes(1);
  wrote.mockRestore();
});

it('the heading names a document\'s company, then the person', async () => {
  const { company } = ORDERS[12];
  ORDERS[12].company = { id: 5, name: 'Harborview Supplies' };
  await open('/json-tree?model=order&id=12');
  expect(await side(/^SO-12, Harborview Supplies, Dana Conrad \(id 12\)$/)).toBeTruthy();
  ORDERS[12].company = company;
});

it('the row of the two sides is as tall as the longer one, or their headings scroll away', () => {
  // jsdom lays nothing out; a maximum of max-content takes only free space, so the row stayed one pane tall (G2).
  const css = readFileSync(`${process.cwd()}/src/pages/tools/JsonTreeApplet.css`, 'utf8');
  expect(/\.jt-compare \{[^}]*\}/.exec(css)![0]).toMatch(/grid-auto-rows: auto;/);
  expect(/\.jt-side-label \{[^}]*\}/.exec(css)![0]).toMatch(/position: sticky; top: 0;/);
});
