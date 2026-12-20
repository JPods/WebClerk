import { describe, expect, it } from 'vitest';
import { applyFieldUpdate, lineColumnFor, lineFieldPath } from '@/apps/transactions/utils/lineFields';
import { placeBeside } from './ExerciseDialog';
import { figureAt, findTarget, isMet, saysChange, typeInto, valueOf } from './exerciseScript';

const form = (html: string) => { const el = document.createElement('div'); el.innerHTML = html; return el; };

describe('findTarget', () => {
  it('finds the one field or button an act names', () => {
    const f = form('<i data-field-path="lines[0].quantity.active">a</i><i data-field-path="lines[1].quantity.active">b</i><button data-wc="span-add">c</button>');
    expect(findTarget(f, { point: 'lines[0].quantity.active', enter: 3 }).textContent).toBe('a');
    expect(findTarget(f, { button: 'span-add' }).textContent).toBe('c');
  });
  it('names a field that is missing or on the form twice', () => {
    const f = form('<i data-field-path="terms"></i><i data-field-path="terms"></i>');
    expect(() => findTarget(f, { point: 'status' })).toThrow('status is not on this form');
    expect(() => findTarget(f, { point: 'terms' })).toThrow('terms is on this form 2 times');
  });
});

describe('what is entered', () => {
  it('is the value, or a moment to the quarter hour', () => {
    const now = new Date(2026, 11, 20, 10, 37, 12).getTime();
    expect(valueOf(3, now)).toBe(3);
    expect(valueOf({ minutes_ago: 120 }, now)).toBe('2026-12-20T08:30');
    expect(valueOf({ minutes_ago: 60 }, now)).toBe('2026-12-20T09:30');
  });
  it('reaches an input as typing does, and says when the field will not take it', () => {
    const heard: string[] = [];
    const input = document.createElement('input');
    input.addEventListener('input', () => heard.push(input.value));
    typeInto(input, 'abc');
    expect(heard).toEqual(['abc']);
    input.type = 'datetime-local';
    expect(() => typeInto(input, 'not a moment')).toThrow('did not take');
  });
});

describe('what is expected', () => {
  const reading = (was: number, is: number, change: number | 'up' | 'down') => ({ of: 'item', field: 'x', was, is, change });
  it('is a change, not a total', () => {
    expect(isMet(reading(98, 96, -2))).toBe(true);
    expect(isMet(reading(98, 95, -2))).toBe(false);
    expect(isMet(reading(4.64, 13.93, 'up'))).toBe(true);
    expect(isMet(reading(4.64, 4.64, 'up'))).toBe(false);
    expect(isMet(reading(5, 4, 'down'))).toBe(true);
  });
  it('reads figures by their path, a list by how many it holds', () => {
    expect(figureAt({ quantity: { on_hand: '96.00' } }, 'quantity.on_hand')).toBe(96);
    expect(figureAt({ config: { times: { entries: [1, 2] } } }, 'config.times.entries')).toBe(2);
    expect(figureAt({}, 'config.times.entries')).toBe(0);
  });
  it('is said plainly', () => {
    expect([saysChange(-2), saysChange(1), saysChange('up'), saysChange(0)]).toEqual(['down 2', 'up 1', 'up', 'no change']);
  });
});

describe('placeBeside', () => {
  const size = { width: 500, height: 150 }, view = { width: 1500, height: 950 };
  const box = (left: number, top: number) => ({ left, right: left + 90, top, bottom: top + 40 });
  it('is under the field, and over it when there is no room', () => {
    expect(placeBeside(box(380, 500), size, view)).toEqual({ left: 380, top: 552 });
    expect(placeBeside(box(380, 850), size, view)).toEqual({ left: 380, top: 688 });
  });
  it('never leaves the screen, nor covers the field', () => {
    expect(placeBeside(box(1400, 500), size, view).left).toBe(988);
    expect(placeBeside(box(380, 400), { width: 500, height: 600 }, view)).toEqual({ left: 482, top: 338 });
  });
});

describe('a line field by its stored path', () => {
  it('is named on the cell and typed in its column', () => {
    expect(lineFieldPath(0, 'qty')).toBe('lines[0].quantity.active');
    expect(lineFieldPath(0, 'short')).toBeUndefined();
    expect(lineColumnFor('invoice', 'quantity.active')).toBe('qty');
    expect(lineColumnFor('receipt', 'quantity.active')).toBe('received');
    expect(lineColumnFor('invoice', 'totals.amount')).toBeUndefined();
  });
  it('changes as the grid changes it', () => {
    expect(applyFieldUpdate({ id: 1, quantity: { active: 1, staged: 1, remaining: 1 } }, 'qty', 3))
      .toEqual({ id: 1, _dirty: true, quantity: { active: 3, staged: 3, remaining: 3 } });
  });
});
