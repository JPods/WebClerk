import { describe, expect, it } from 'vitest';
import { savedNotes } from '../workorderApi';

// The server changes a zero cost on found stock to the item's average and says so (Bill, Q560):
// every screen that corrects stock follows its own words with the server's.
describe('savedNotes', () => {
  it('follows the page\'s words with what the server said', () => {
    expect(savedNotes({ messages: ['A: changed.', 'B: changed.'] })).toBe(' A: changed. B: changed.');
  });
  it('adds nothing when the server said nothing', () => {
    expect(savedNotes({ record: {} })).toBe('');
    expect(savedNotes(undefined)).toBe('');
  });
});
