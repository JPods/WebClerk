/**
 * Numbers the server did or did not send. A missing number is missing: it is shown as nothing, or
 * named as not available, never as 0 and never as "Paid".
 */

export const NOT_AVAILABLE = 'Not available';

/** The value as a number; undefined when it did not come. */
export function given(value: unknown): number | undefined {
  if (value === null || value === undefined || value === '') return undefined;
  const n = Number(value);
  return Number.isNaN(n) ? undefined : n;
}

/** The sum; undefined when any part of it did not come, for a sum with a part missing is wrong. */
export function sumGiven(values: unknown[]): number | undefined {
  const numbers = values.map(given);
  return numbers.some((n) => n === undefined) ? undefined : numbers.reduce<number>((s, n) => s + (n as number), 0);
}
