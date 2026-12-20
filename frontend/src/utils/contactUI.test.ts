/** A person's own saved choice, or the one default (Bill's forms open for editing, 2026-12-20). */
import { describe, expect, it } from 'vitest';
import { personUI } from './contactUI';

const auto = (user: any) => personUI<boolean>(user, 'detail.auto_edit');

describe('personUI', () => {
  it('opens forms for editing when the person saved nothing', () => {
    for (const user of [null, {}, { config: null }, { config: {} }, { config: { ui: { theme: { active: 'light' } } } }]) {
      expect(auto(user)).toBe(true);
    }
  });
  it('keeps what the person saved', () => {
    expect(auto({ config: { ui: { detail: { auto_edit: false } } } })).toBe(false);
    expect(auto({ config: { ui: { detail: { auto_edit: true } } } })).toBe(true);
  });
  it("does not take another person's choice left in this browser", () => {
    localStorage.setItem('wc3_config_ui', JSON.stringify({ detail: { auto_edit: false } }));
    expect(auto({ config: {} })).toBe(true);
    localStorage.clear();
  });
});
