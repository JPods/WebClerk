import { describe, expect, it, vi } from 'vitest';
import { costFiguresChanged, withCostReason } from './costReason';

const loaded = { id: 7, version: 3, cost: { standard: 3, last: 3.57, avg: 3.57, currency: 'USD', history: [{ field: 'last' }], components: {} } };

describe('a cost changed by hand is asked why (Q908)', () => {
  it('names each figure that differs, and no figure a person does not type', () => {
    expect(costFiguresChanged(loaded.cost, { ...loaded.cost, last: 5.6, avg: 9, currency: 'CAD', history: [], log: [] }))
      .toEqual(['cost.last 3.57 → 5.6']);
    expect(costFiguresChanged(loaded.cost, { ...loaded.cost, standard: '3.0', last: '3.57', landed: 0 })).toEqual([]);
    expect(costFiguresChanged(loaded.cost, { ...loaded.cost, landed: 4, components: { freight: 1.5 } }))
      .toEqual(['cost.components.freight nothing → 1.5', 'cost.landed nothing → 4']);
  });

  it('sends the reason typed as _reason, with the change', () => {
    const ask = vi.fn<(words: string) => string>(() => '  the vendor raised it ');
    const body = { id: 7, version: 3, cost: { ...loaded.cost, last: 5.6 } };
    expect(withCostReason('item', loaded, body, ask)).toEqual({ ...body, _reason: 'the vendor raised it' });
    expect(ask).toHaveBeenCalledTimes(1);
    expect(ask.mock.calls[0][0]).toContain('You changed cost.last 3.57 → 5.6. Why?');
    expect(ask.mock.calls[0][0]).toContain('Leave it blank to save without a reason');
  });

  it('saves without a reason when the answer is blank: it is asked for, never required', () => {
    const body = { id: 7, version: 3, cost: { ...loaded.cost, last: 5.6 } };
    expect(withCostReason('item', loaded, body, () => '   ')).toEqual(body);
    expect(withCostReason('item', loaded, body, () => undefined)).toEqual(body);
  });

  it('saves nothing when the person chooses Cancel', () => {
    expect(withCostReason('item', loaded, { id: 7, cost: { ...loaded.cost, last: 5.6 } }, () => null)).toBeNull();
  });

  it('does not ask when no cost figure changed, nor on another model', () => {
    const ask = vi.fn<(words: string) => string>(() => 'x');
    const renamed = { id: 7, version: 3, name: 'Renamed' };
    expect(withCostReason('item', loaded, renamed, ask)).toBe(renamed);
    const cleared = { id: 7, version: 3, cost: { ...loaded.cost, log: [] } };              // the agents' cost.log, cleared
    expect(withCostReason('item', loaded, cleared, ask)).toBe(cleared);
    const order = { id: 9, cost: { unit: 4 } };
    expect(withCostReason('order', { cost: { unit: 3 } }, order, ask)).toBe(order);
    expect(ask).not.toHaveBeenCalled();
  });
});
