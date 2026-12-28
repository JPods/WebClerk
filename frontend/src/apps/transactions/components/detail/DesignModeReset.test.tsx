/** Who is offered the layout's two shared buttons: an admin resets, a superuser also saves for everyone (Q801). */
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

vi.mock('react-redux', () => ({ useDispatch: () => vi.fn() }));
vi.mock('@/api/wcapi', () => ({ getViewLeaves: async () => [], resetLayout: vi.fn(), saveRecord: vi.fn() }));
vi.mock('@/hooks/useDetailLayout', () => ({ myFormColumns: () => null, saveMyFormColumns: vi.fn() }));

import DesignMode from './DesignMode';

const layout: any = { sections: [{ type: 'header', columns: [{ fields: [{ field: 'ida', label: 'ida' }] }] }] };
const shown = (who: object) => {
  render(<DesignMode layout={layout} modelName="order" onLayoutChange={() => {}} {...who} />);
  return ['Reset to default', 'Save for everyone'].map((name) => !!screen.queryByText(name));
};

describe('the layout buttons', () => {
  it('an admin resets, and does not save for everyone', () => {
    expect(shown({ mayReset: true, isSuperuser: false })).toEqual([true, false]);
  });
  it('a superuser does both', () => {
    expect(shown({ mayReset: true, isSuperuser: true })).toEqual([true, true]);
  });
  it('anyone else does neither', () => {
    expect(shown({})).toEqual([false, false]);
  });
});
