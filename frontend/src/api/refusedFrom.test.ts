import { describe, expect, it } from 'vitest';
import { refusedFrom } from './wcapi';

const refused = (message: string, details: unknown) =>
  refusedFrom({ response: { status: 400, data: { message, error: { code: 'x', details } } } }).message;

describe('refusedFrom — the sentence a person reads', () => {
  it('names the cause in plain details', () => {
    expect(refused('Invalid field values', { terms: ['unknown'] })).toBe('Invalid field values: terms: unknown');
  });
  it.each([
    ['Purchase PO-37 is canceled: to receive against it, set its status back to released first.', { model: 'purchase', id: 37, status: 'canceled' }],
    ['Nothing is owed.', { line_id: 102, received: 5 }],
    ['Sam Sales is editing this record until 06:43 UTC. It opens when they leave it or the hold runs out.', { held_by: 'Sam Sales', until: '2026-12-30T06:43:48.937000Z' }],
    ['Is this the customer you meant?', { status: 'void' }],
    ['It says "wait."', { fields: ['amount', 'status'] }],
    ['Your role may not change cash records. Ask someone whose role does.', 'cash'],
  ])('ends at the sentence: details stay in the answer for the program (%s)', (sentence, details) => {
    const answer = refusedFrom({ response: { status: 409, data: { message: sentence, error: { code: 'x', details } } } });
    expect(answer.message).toBe(sentence);
    expect(answer.details).toEqual(details);
  });
  it('never prints a record', () => {
    expect(refused('Nothing is in stock.', { short: [{ item: 'A', asked: 5 }] })).toBe('Nothing is in stock.');
  });
});
