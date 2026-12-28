import { expect, it } from 'vitest';
import { applyFieldUpdate, LINE_COLUMNS } from '../lineFields';

const line = (commission: object) => ({ totals: { amount: 100, cost: 40 }, commission });

it('a rate on a line shared with a rep this reader is not shown sends no basis and no total', () => {
  const { commission } = applyFieldUpdate(line({ reps: [{ rep_id: 3, rate_pct: 5, basis: 'margin' }] }), 'comm_rate', 10);
  expect(commission).toEqual({ reps: [expect.objectContaining({ rep_id: 3, rate_pct: 10, amount: 6 })] });
});

it('a rate on any other line sends both, as before', () => {
  expect(applyFieldUpdate(line({ basis: 'margin', reps: [{ rep_id: 3 }] }), 'comm_rate', 10).commission).toMatchObject({ basis: 'margin', total: 6 });
  expect(applyFieldUpdate(line({}), 'comm_rate', 10).commission).toMatchObject({ basis: 'revenue', total: 10 });
});

it('a rate on a line that names no rep is refused, and 0 is not', () => {
  const refuse = LINE_COLUMNS.comm_rate.refuse!;
  expect(refuse(line({}), 5)).toMatch(/names none/);
  expect(refuse(line({}), 0)).toBeUndefined();
  expect(refuse(line({ reps: [{ rep_id: 3 }] }), 5)).toBeUndefined();
});
