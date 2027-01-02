/** Contact Paste (backend/tools/contact_paste.html): what it sorts, and what it sends to wcapi. */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

const page = readFileSync(resolve(__dirname, '../../../../backend/tools/contact_paste.html'), 'utf8');
const script = page.match(/<script>([\s\S]*)<\/script>/)![1];
let tool: any;
const plain = (row: any) => Object.fromEntries(Object.entries(row.cells).map(([k, v]: any) => [k, v.text]));
const button = (id: string) => document.getElementById(id) as HTMLButtonElement;
const paste = (text: string) => { (document.getElementById('paste') as HTMLTextAreaElement).value = text; button('sort').click(); };

beforeEach(() => {
  document.body.innerHTML = page.match(/<body>([\s\S]*)<script>/)![1];
  tool = new Function(`${script}; return { sortText, repeats };`)();
});
afterEach(() => vi.unstubAllGlobals());

it('sorts one person per line', () => {
  const rows = tool.sortText('Dr. Ann van der Berg, CEO, Acme Tools Inc, 612-555-1234, Ann@Example.com\nBob Ray Jr., VP Sales, Bolt LLC, bob@example.com');
  expect(rows.map(plain)).toEqual([
    { name_prefix: 'Dr.', name_first: 'Ann', name_last: 'van der Berg', title: 'CEO', company: 'Acme Tools Inc', phone: '612-555-1234', email: 'ann@example.com' },
    { name_first: 'Bob', name_last: 'Ray', name_suffix: 'Jr.', title: 'VP Sales', company: 'Bolt LLC', email: 'bob@example.com' }]);
});

it('sorts an email signature, and the next person after a blank line', () => {
  const rows = tool.sortText('Ann Lee\nPurchasing Manager\nAcme Inc\nPhone: 612-555-1234\n12 Main St\nSuite 4\nSt. Paul, MN 55101\n\nBob Ray\nbob@example.com');
  expect(rows.map(plain)).toEqual([
    { name_first: 'Ann', name_last: 'Lee', title: 'Purchasing Manager', company: 'Acme Inc', phone: '612-555-1234', address1: '12 Main St', address2: 'Suite 4', city: 'St. Paul', state: 'MN', zip: '55101' },
    { name_first: 'Bob', name_last: 'Ray', email: 'bob@example.com' }]);
});

it('reads spreadsheet rows by their headings, and leaves an unknown column over, named', () => {
  const [row] = tool.sortText('First Name,Last Name,Company,District\nAnn,Lee,"Acme, Inc",7');
  expect([plain(row), row.left]).toEqual([{ name_first: 'Ann', name_last: 'Lee', company: 'Acme, Inc' }, ['District: 7']]);
});

const names = (text: string) => tool.sortText(text).map((r: any) => [r.cells.name_first?.text, r.cells.name_last?.text]);

it.each([
  ['a phone under each name', 'Ann Lee\n612-555-1234\nBob Ray\n612-555-9999'],
  ['first and last in two columns', 'Ann,Lee,612-555-1234\nBob,Ray,612-555-9999'],
  ['names alone, blank lines between', 'Ann Lee\n\nBob Ray'],
  ['the company first', 'Acme Inc\nAnn Lee\n612-555-1234\n\nBolt LLC\nBob Ray\n612-555-9999'],
  ['last, first', 'Lee, Ann\nRay, Bob'],
  ['last, first with an email', 'Lee, Ann, ann@example.com\nRay, Bob, bob@example.com'],
  ['a mail program\'s list', '"Lee, Ann" <ann@example.com>; Bob Ray <bob@example.com>'],
  ['a name column written last, first', 'Name,Email\n"Lee, Ann",ann@example.com\nBob Ray,bob@example.com'],
])('keeps two people apart: %s', (_, text) => expect(names(text)).toEqual([['Ann', 'Lee'], ['Bob', 'Ray']]));

it('keeps one person whole: two emails, a blank line in the signature, short labels', () => {
  const two = tool.sortText('Ann Lee\nann@example.com\nann@home.example\n612-555-1234');
  expect([two.length, plain(two[0]).phone, two[0].left]).toEqual([1, '612-555-1234', ['ann@home.example']]);
  const rows = tool.sortText('Ann Lee\nCEO\n\nAcme Inc\nO: 612-555-1234\nM: 612-555-9999\nE: ann@example.com');
  expect(rows.map(plain)).toEqual([{ name_first: 'Ann', name_last: 'Lee', title: 'CEO', company: 'Acme Inc', phone: '612-555-1234', phone2: '612-555-9999', email: 'ann@example.com' }]);
});

it('reads a mail program\'s export: its headings, and a line break inside a quoted cell', () => {
  const rows = tool.sortText('First Name,Last Name,E-mail Address,Mobile Phone,Business Street,Business Country/Region,Home City\nAnn,Lee,ann@example.com,612-555-1234,"12 Main St\nSuite 4",Canada,Paris\nBob,Ray,bob@example.com,,,,');
  expect(rows.map(plain)).toEqual([
    { name_first: 'Ann', name_last: 'Lee', email: 'ann@example.com', phone: '612-555-1234', address1: '12 Main St, Suite 4', country: 'CA', city: 'Paris' },
    { name_first: 'Bob', name_last: 'Ray', email: 'bob@example.com' }]);
});

it('reads phones and addresses from other countries', () => {
  expect(plain(tool.sortText('Ann Lee\n+44 20 7946 0958\n10 Downing Street\nLondon\nSW1A 2AA\nUnited Kingdom')[0])).toEqual({
    name_first: 'Ann', name_last: 'Lee', phone: '+44 20 7946 0958', address1: '10 Downing Street', city: 'London', zip: 'SW1A 2AA', country: 'GB' });
  expect(plain(tool.sortText('Ann Lee\n12 King St\nToronto, ON M5V 2T6\nCanada')[0])).toEqual({
    name_first: 'Ann', name_last: 'Lee', address1: '12 King St', city: 'Toronto', state: 'ON', zip: 'M5V 2T6', country: 'CA' });
});

it('marks a person pasted twice', () => {
  const rows = tool.sortText('Ann Lee, ann@example.com, 612-555-1234\nAnn Lee, ann@example.com');
  expect(tool.repeats(rows)).toEqual([undefined, 0]);
});

it('shows pasted text as text', () => {
  paste('Ann Lee, <img src=x onerror=alert(1)>, ann@example.com');
  expect(document.querySelector('#grid img')).toBeNull();
  expect(document.getElementById('grid')!.textContent).toContain('<img src=x');
});

/** A server that answers from `answer`, and keeps what was asked. */
function server(answer: (method: string, path: string) => any) {
  const sent: [string, string, any][] = [];
  vi.stubGlobal('fetch', vi.fn(async (path: string, init: any) => {
    const data = path === '/wcapi/token_refresh/' ? { access: `h.${btoa(JSON.stringify({ athena_key: 'k' }))}.s` } : answer(init.method, path);
    if (init.body && path !== '/wcapi/token_refresh/') expect(init.headers['X-Athena-Validated']).toMatch(/^[0-9a-f]{64}$/);
    if (path !== '/wcapi/token_refresh/') sent.push([init.method, path, init.body ? JSON.parse(init.body) : undefined]);
    const failed = data instanceof Error;
    return { ok: !failed, status: failed ? 400 : 200, json: async () => (failed ? { status: 'fail', message: data.message } : { status: 'success', data }) };
  }));
  return sent;
}

it('saves the contact, then its phone and address; a second try makes no second contact', async () => {
  let refuse = true, id = 10;
  const sent = server((method, path) => {
    if (method === 'GET') return { results: [] };
    if (method === 'POST') return { id: (id += 1) };
    return path.startsWith('/wcapi/phone/') && refuse ? new Error('Phone refused') : { id };
  });
  paste('Ann Lee, ann@example.com, 612-555-1234, 12 Main St');
  button('save').click();
  await vi.waitFor(() => expect(document.getElementById('grid')!.textContent).toContain('Phone refused'));
  refuse = false;
  button('save').click();
  await vi.waitFor(() => expect(document.getElementById('grid')!.textContent).toContain('saved: contact 11'));
  expect(sent.filter(([m]) => m === 'POST').map(([, p]) => p)).toEqual(['/wcapi/contact/', '/wcapi/phone/', '/wcapi/address/']);
  expect(sent).toContainEqual(['PUT', '/wcapi/contact/11/', { name_first: 'Ann', name_last: 'Lee', email: 'ann@example.com' }]);
  expect(sent).toContainEqual(['PUT', '/wcapi/phone/12/', { contact_id: 11, number: '612-555-1234' }]);
  expect(sent).toContainEqual(['PUT', '/wcapi/address/13/', { contact_id: 11, address1: '12 Main St' }]);
});

it('does not save a person already here unless asked', async () => {
  const sent = server((method) => (method === 'GET' ? { results: [{ id: 5, name_first: 'Ann', name_last: 'Lee' }] } : { id: 9 }));
  paste('Ann Lee, 612-555-1234');
  button('save').click();
  await vi.waitFor(() => expect(document.getElementById('grid')!.textContent).toContain('may already be here'));
  expect(sent.every(([m]) => m === 'GET')).toBe(true);
  (document.querySelector('#grid input[type=checkbox]') as HTMLInputElement).click();
  button('save').click();
  await vi.waitFor(() => expect(document.getElementById('grid')!.textContent).toContain('saved: contact 9'));
});

const grid = () => document.getElementById('grid')!.textContent;
const cell = (label: string) => {
  const at = [...document.querySelectorAll('#grid th')].findIndex((th) => th.textContent === label);
  return document.querySelectorAll('#grid tbody td')[at] as HTMLElement;
};
const type = (label: string, text: string) => {
  cell(label).dispatchEvent(new MouseEvent('dblclick'));
  const input = cell(label).querySelector('input')!;
  input.value = text;
  input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
};

it('shows what the server says it did not save', async () => {
  server((method) => (method === 'GET' ? { results: [] } : { id: 9, messages: ['Not saved: title. The sales role may not change it.'] }));
  paste('Ann Lee, CEO');
  button('save').click();
  await vi.waitFor(() => expect(grid()).toContain('saved: contact 9'));
  expect(grid()).toContain('Not saved: title');
});

it('takes no change while it saves', async () => {
  let go = () => {};
  const held = new Promise<void>((r) => { go = r; });
  server((method) => (method === 'GET' ? { results: [] } : { id: 9 }));
  const answer = fetch;
  vi.stubGlobal('fetch', async (path: string, init: any) => { if (init.method === 'PUT') await held; return answer(path, init); });
  paste('Ann Lee, ann@example.com');
  button('save').click();
  await vi.waitFor(() => expect(button('sort').disabled && button('clear').disabled).toBe(true));
  cell('last').dispatchEvent(new MouseEvent('dblclick'));
  expect(document.querySelector('#grid input')).toBeNull();
  go();
  await vi.waitFor(() => expect(grid()).toContain('saved: contact 9'));
  expect(button('sort').disabled).toBe(false);
});

it('looks again for the person when the first try made nothing, and when the row becomes someone else', async () => {
  let down = true;
  const sent = server((method, path) => {
    if (method === 'GET') return { results: path.includes('Ann') ? [{ id: 5, name_first: 'Ann' }] : [] };
    return down ? new Error('Down') : { id: 9 };
  });
  paste('Bob Ray, 612-555-1234');
  button('save').click();
  await vi.waitFor(() => expect(grid()).toContain('Down'));
  down = false;
  type('first', 'Ann');
  button('save').click();
  await vi.waitFor(() => expect(grid()).toContain('may already be here'));
  (document.querySelector('#grid input[type=checkbox]') as HTMLInputElement).click();
  type('last', 'Lee');                                        // someone else now: the tick no longer holds
  button('save').click();
  await vi.waitFor(() => expect(sent.filter(([m]) => m === 'GET').length).toBe(3));
  await vi.waitFor(() => expect(button('save').disabled).toBe(false));
  expect(sent.filter(([m]) => m === 'PUT')).toEqual([]);
});

it('does not offer another person with an email already here, and sends no country it cannot keep', async () => {
  const sent = server((method) => (method === 'GET' ? { results: [{ id: 5, name_first: 'Ann' }] } : { id: 9 }));
  paste('Ann Lee, ann@example.com');
  button('save').click();
  await vi.waitFor(() => expect(grid()).toContain('already has this email'));
  expect(document.querySelector('#grid input[type=checkbox]')).toBeNull();
  type('country', 'Atlantis');
  button('save').click();
  await vi.waitFor(() => expect(grid()).toContain('country takes two letters'));
  expect(sent.every(([m]) => m === 'GET')).toBe(true);
});
