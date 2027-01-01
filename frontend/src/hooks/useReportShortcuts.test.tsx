/** Cmd+P prints for the page in front: a page kept behind another window does not answer it (live walk 2027-01-01). */
import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, waitFor } from '@testing-library/react';

const getRecords = vi.hoisted(() => vi.fn(async () => ({ results: [] })));
vi.mock('@/api/wcapi', () => ({ getRecords }));
import { useReportShortcuts } from './useReportShortcuts';
import { WindowInFront } from '@/context/WindowInFrontContext';

afterEach(cleanup);
it('answers only when its window is in front', async () => {
  const onOpenSelector = vi.fn();
  const Page = () => { useReportShortcuts({ model: 'order', enabled: true, onPrintPrimary: vi.fn(), onOpenSelector }); return null; };
  const at = (front: boolean) => <WindowInFront.Provider value={front}><Page /></WindowInFront.Provider>;
  const { rerender } = render(at(false));
  await waitFor(() => expect(getRecords).toHaveBeenCalled());
  const cmdP = () => fireEvent.keyDown(document.body, { key: 'p', metaKey: true, ctrlKey: true });
  cmdP();
  expect(onOpenSelector).not.toHaveBeenCalled();
  rerender(at(true));
  cmdP();
  expect(onOpenSelector).toHaveBeenCalledTimes(1);
});
