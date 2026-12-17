import { describe, expect, it } from 'vitest';
import { refusedFrom } from './wcapi';

const refused = (message: string, details: unknown) =>
  refusedFrom({ response: { status: 400, data: { message, error: { code: 'x', details } } } }).message;

describe('refusedFrom — the sentence a person reads', () => {
  it('names the cause in plain details', () => {
    expect(refused('Invalid field values', { terms: ['unknown'] })).toBe('Invalid field values: terms: unknown');
  });
  it('never prints a record', () => {
    expect(refused('Nothing is in stock.', { short: [{ item: 'A', asked: 5 }] })).toBe('Nothing is in stock.');
  });
});
