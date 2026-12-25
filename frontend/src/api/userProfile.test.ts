import { beforeEach, describe, expect, it, vi } from 'vitest';

const createRecord = vi.fn<(...args: unknown[]) => Promise<{ id: number }>>(async () => ({ id: 1 }));
vi.mock('./wcapi', () => ({ createRecord: (...args: unknown[]) => createRecord(...args) }));
vi.mock('./axios', () => ({ default: {}, notionClient: {} }));

import { postEmail, postPhone } from './userProfile';

describe('/profile — a person\'s own phone and email name their owner (L1-001)', () => {
  beforeEach(() => createRecord.mockClear());
  it('sends the signed-in person as contact_id', async () => {
    await postPhone(7, { number: '+12175550100' });
    await postEmail('7', { email: 'me@example.com' });
    expect(createRecord.mock.calls).toEqual([
      ['phone', { number: '+12175550100', contact_id: 7 }],
      ['email', { email: 'me@example.com', contact_id: 7 }],
    ]);
  });
  it('saves nothing when nobody is signed in: a record with no owner is nobody\'s', () => {
    expect(() => postPhone(undefined, { number: '+12175550100' })).toThrow(/nobody is signed in/);
    expect(() => postEmail(0, { email: 'me@example.com' })).toThrow(/nobody is signed in/);
    expect(createRecord).not.toHaveBeenCalled();
  });
});
