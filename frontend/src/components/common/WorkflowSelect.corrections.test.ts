import { describe, expect, it } from 'vitest';
import { ACTION_CONFIGS } from './WorkflowSelect';

describe('alice_observation commands — a proposed correction is confirmed or refused, one row at a time', () => {
  const entries = ACTION_CONFIGS.alice_observation;
  it('offers confirm and refuse, each a command that asks first', () => {
    expect(entries.map((a) => a.command)).toEqual(['confirm', 'refuse']);
    expect(entries.every((a) => !!a.confirm && a.reload)).toBe(true);
  });
  it('offers them only on a correction nobody has decided', () => {
    const shown = (record: unknown) => entries.filter((a) => a.when!(record)).length;
    expect(shown({ category: 'correction', status: 'proposed' })).toBe(2);
    expect(shown({ category: 'correction', status: 'confirmed' })).toBe(0);
    expect(shown({ category: 'correction', status: 'stale' })).toBe(0);
    expect(shown({ category: 'anomaly', status: 'proposed' })).toBe(0);
    expect(shown(null)).toBe(0);
  });
  it('says a stale row was not confirmed', () => {
    expect(entries[0].done!({ status: 'stale' })).toBe('Not confirmed');
    expect(entries[0].done!({ status: 'confirmed' })).toBe('Confirmed');
  });
});
