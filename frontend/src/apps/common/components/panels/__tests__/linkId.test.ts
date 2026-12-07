import { describe, expect, it } from 'vitest';
import { linkId } from '../LinkedRecordsPanel';

// An invoice serves its customer as `customer: 5613`; a contact added from the invoice's panel
// takes that customer (2026-12-07: Mark Twain was made from invoice 175 with no customer).
describe('linkId', () => {
  it('reads an id served as a number', () => expect(linkId(5613)).toBe(5613));
  it('reads an id served as an expanded link', () => expect(linkId({ id: 5613, company: 'Riverside' })).toBe(5613));
  it('is null when the parent has no link', () => {
    for (const v of [null, undefined, 0, '', {}, { id: null }]) expect(linkId(v)).toBeNull();
  });
});
