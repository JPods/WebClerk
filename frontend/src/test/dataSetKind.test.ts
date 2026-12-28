/** The label of the data has one source, the server's DATA_SET_KIND; a missing or wrong one stops the build (D1). */
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, beforeEach, expect, it } from 'vitest';
import { readDataSet } from '../../dataSetKind';

let root: string;
const read = (dotenv: string | null, env = {}, frontendEnv = {}) => {
  if (dotenv !== null) fs.writeFileSync(path.join(root, 'backend/.env'), dotenv);
  return readDataSet(path.join(root, 'frontend'), env as NodeJS.ProcessEnv, frontendEnv);
};
beforeEach(() => {
  root = fs.mkdtempSync(path.join(os.tmpdir(), 'dataset-'));
  fs.mkdirSync(path.join(root, 'backend')); fs.mkdirSync(path.join(root, 'frontend'));
});
afterEach(() => fs.rmSync(root, { recursive: true, force: true }));

it.each([['demo', 'DATA_SET_KIND=demo\n'], ['live', 'A=1\r\nDATA_SET_KIND = "LIVE"\r\n'], ['training', "DATA_SET_KIND='training'"],
  ['dev', '# DATA_SET_KIND=live\nDATA_SET_KIND=dev\n']])('says %s where the server does', (kind, dotenv) => {
  expect(read(dotenv)).toEqual({ kind, name: 'Unknown' });
});
it('takes the environment over the file, as the server does, and the name beside it', () => {
  expect(read('DATA_SET_KIND=live\nDATA_SET_NAME=My WebClerk\n', { DATA_SET_KIND: 'demo' })).toEqual({ kind: 'demo', name: 'My WebClerk' });
});
it.each([['no file', null], ['no line', 'DEBUG=False\n'], ['an empty line', 'DATA_SET_KIND=\n']])('stops on %s', (_what, dotenv) => {
  expect(() => read(dotenv)).toThrow('DATA_SET_KIND is not set');
});
it('stops on a kind that is none', () => expect(() => read('DATA_SET_KIND=production\n')).toThrow('is "production"'));
it('stops where an old line says otherwise, and passes one that agrees', () => {
  expect(() => read('DATA_SET_KIND=demo\n', {}, { VITE_DATA_SET_KIND: 'live' })).toThrow('Only DATA_SET_KIND is read');
  expect(read('DATA_SET_KIND=demo\n', {}, { VITE_DATA_SET_KIND: 'demo' }).kind).toBe('demo');
});
