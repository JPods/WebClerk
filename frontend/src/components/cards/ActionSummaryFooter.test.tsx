/** The form's Next Action block reads refs, loads no Action, and opens the action on click. */
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render } from '@testing-library/react';

const api = vi.hoisted(() => ({ getRecord: vi.fn(), getRecords: vi.fn() }));
vi.mock('@/api/wcapi', () => api);

import ActionSummaryFooter from './ActionSummaryFooter';

const props = (data: any) => ({ spec: {} as any, data, isEditing: false, onChange: vi.fn() });

describe('ActionSummaryFooter', () => {
  it('shows entry [0] from refs and opens that action, loading nothing', () => {
    const open = vi.spyOn(window, 'open').mockReturnValue(null);
    const data = { refs: { links: { action: [{ id: 4, action: 'Call back', assigned_to: 'Ann Lee', dt_deadline: 0, status: 'open' }] } } };
    const { getByText, container } = render(<ActionSummaryFooter {...props(data)} />);
    expect(container.querySelector('[data-wc="next-action-text"]')!.textContent).toBe('Call back — Ann Lee — open');
    fireEvent.click(getByText('Next Action'));
    expect(open).toHaveBeenCalledWith('/action?id=4', '_blank');
    expect(api.getRecord).not.toHaveBeenCalled();
    expect(api.getRecords).not.toHaveBeenCalled();
    open.mockRestore();
  });

  it('shows a dash and opens nothing when there is no action', () => {
    const open = vi.spyOn(window, 'open').mockReturnValue(null);
    const { getByText, container } = render(<ActionSummaryFooter {...props({ refs: {} })} />);
    expect(container.querySelector('[data-wc="next-action-text"]')!.textContent).toBe('—');
    fireEvent.click(getByText('Next Action'));
    expect(open).not.toHaveBeenCalled();
    open.mockRestore();
  });
});
