import { describe, it, expect } from 'vitest';
import { BORN_UNDER_ACTION } from '../LinkedRecordsPanel';

describe('documents made from an Action (Bill, 2026-11-29)', () => {
  it('are a purchase, work order, cash or return (a negative invoice)', () => {
    expect(BORN_UNDER_ACTION).toEqual(['purchase', 'workorder', 'cash', 'invoice']);
  });
});
