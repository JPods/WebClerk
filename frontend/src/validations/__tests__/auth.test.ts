import { describe, it, expect } from 'vitest';
import { loginSchema } from '../auth';

describe('sign-in asks for a password and leaves its length to the server', () => {
  it.each([1, 21, 43, 128, 300])('sends one of %i characters', (length) => {
    expect(loginSchema.safeParse({ email: 'pat@example.com', password: 'x'.repeat(length) }).success).toBe(true);
  });
  it('sends no empty one', () => {
    expect(loginSchema.safeParse({ email: 'pat@example.com', password: '' }).success).toBe(false);
  });
});
