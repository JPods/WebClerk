/** The Defaults page tells each person truly what they may change (browser pass 2026-12-30, defect 14): an admin was
 *  shown a live "Agents may sign off" box under "You can read these. A superuser changes them." The server takes that
 *  switch from the owner or an admin (setting~agent_sign_off) and the rest of the page from a superuser. */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';

const who = vi.hoisted(() => ({ user: { role: 'admin', is_superuser: false } as any, mayEdit: false }));
vi.mock('react-redux', () => ({ useDispatch: () => vi.fn(), useSelector: (pick: any) => pick({ auth: { user: who.user } }) }));
vi.mock('@/store/slices/toastSlice', () => ({ showToast: (x: unknown) => x }));
vi.mock('@/hooks/useRecordForm', () => ({ refusalMessage: (e: any) => String(e) }));
vi.mock('@/api/axios', () => ({ default: { get: async () => ({ data: { data: { automatic_email: { invoice: false } } } }), post: vi.fn() } }));
vi.mock('@/api/wcapi', () => ({
  getRecords: async (_model: string, ask: any) => ({ results: ask.purpose === 'wc:console'
    ? [{ config: { models: ['order'], shared: ['terms'], formatting: [] } }]
    : ask.purpose === 'wc:company_profile' ? [{ id: 7, version: 1, config: { sign_off: { agents: false } } }]
      : [{ id: 8, version: 1, parent_model: 'order', config: { defaults: { fields: { terms: 'N30' } } } }] }),
  mayEditRecord: async () => who.mayEdit, saveRecord: vi.fn(), recordPath: (m: string, id: number) => `/wcapi/${m}/${id}/`,
}));
import DefaultsConsole from './DefaultsConsole';

afterEach(cleanup);
const show = async (user: any, mayEdit: boolean) => {
  Object.assign(who, { user, mayEdit });
  render(<DefaultsConsole />);
  await screen.findByText(/Agents may sign off/);
  await screen.findByText('Emails sent automatically');
  return {
    box: screen.queryByRole('checkbox', { name: /Agents may sign off/ }) as HTMLInputElement | null,
    notice: document.querySelector('[data-wc="defaults-read-only"]'),
    switchBlock: document.querySelector('[data-wc="agent-sign-off"]')!,
  };
};
/** Is `a` before `b` on the page? */
const before = (a: Element, b: Element) => !!(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);

describe('the Defaults page says who changes what', () => {
  it('an admin: the sign-off box is live, says whose it is, and is not under "a superuser changes it"', async () => {
    const { box, notice, switchBlock } = await show({ role: 'admin' }, false);
    expect(box).not.toBeNull();
    expect(switchBlock.textContent).toContain('The owner or an admin changes this.');
    expect(notice!.textContent).toBe('You can read what follows. A superuser changes it.');
    expect(before(switchBlock, notice!)).toBe(true);
    // What follows the sentence is read-only for the admin: no other box to tick.
    expect(screen.getAllByRole('checkbox')).toEqual([box]);
  });
  it('accounting, whom the server refuses: no box anywhere, the value is read', async () => {
    const { box, switchBlock } = await show({ role: 'accounting' }, false);
    expect(box).toBeNull();
    expect(switchBlock.textContent).toContain('Agents may sign off: no');
    expect(screen.queryAllByRole('checkbox')).toEqual([]);
  });
  it('the owner is shown no read-only sentence', async () => {
    const { box, notice } = await show({ role: 'admin', is_superuser: true }, true);
    expect(box).not.toBeNull();
    expect(notice).toBeNull();
  });
});
