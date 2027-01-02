/** The Doors tab of the Alice page: what it lists is what the server has. */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
const h = vi.hoisted(() => ({ everyRecord: vi.fn() }));
vi.mock('@/api/everyRecord', () => ({ everyRecord: h.everyRecord }));
import DoorsTab from './DoorsTab';
import { BASICS, COMMAND_GROUPS, IMPORTABLE } from './wcapiCommands';

const backend = (path: string) => readFileSync(resolve(__dirname, '../../../../backend/apps', path), 'utf8');

beforeEach(() => { h.everyRecord.mockReset().mockResolvedValue([
  { id: 65, name: 'UPS', status: 'draft' }, { id: 68, name: 'WC_HQ Upstream', status: 'active' }]); });
afterEach(cleanup);

it('names every command the server has, each once, and no other', () => {
  const source = backend('core/services/verbs.py');
  const start = source.indexOf('VERBS: Dict');
  const block = source.slice(start, source.indexOf('\n}', start));
  const server = new Set([...block.matchAll(/^ {4}'(\w+)':/gm)].map((m) => m[1]));
  const shown = [...BASICS.map((b) => b.name), ...COMMAND_GROUPS.flatMap((g) => g.commands.map(([name]) => name))];
  expect(server.size).toBeGreaterThan(100);
  expect([...shown].sort()).toEqual([...server].sort());
});

it('names the models a bundle may bring in, as the importer does', () => {
  const line = backend('sync/services/bundle_import.py').match(/^IMPORTABLE = \(([^)]*)\)/m)![1];
  expect([...line.matchAll(/'(\w+)'/g)].map((m) => m[1])).toEqual(IMPORTABLE);
  expect(IMPORTABLE).not.toContain('cash');     // when it is, the statement example changes
});

it('shows staged and active Connections, and opens every link in its own window', async () => {
  render(<DoorsTab />);
  expect((await screen.findByRole('link', { name: /^UPS/ })).getAttribute('href')).toBe('/db/connection?id=65');
  expect(screen.getByText(/^Staged/).parentElement?.textContent).toContain('UPS');
  expect(screen.getByText('Active').parentElement?.textContent).toContain('WC_HQ Upstream');
  expect(screen.getByRole('link', { name: /^Contact Paste/ }).getAttribute('href')).toBe('/tools/contact_paste.html');
  for (const link of screen.getAllByRole('link')) expect(link.getAttribute('target')).toBe('_blank');
});

it('says so when the Connections cannot be read', async () => {
  h.everyRecord.mockRejectedValue(new Error('403'));
  render(<DoorsTab />);
  expect(await screen.findByText('The Connections were not loaded: 403')).toBeTruthy();
});
