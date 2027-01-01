// @vitest-environment jsdom
// The card's .on_order and .committed were always "—": no code writes those names. What is on purchase orders and on
// sales orders is quantity.on_po and quantity.on_so, as on the item form (live test 2027-01-01).
import { expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

const get = vi.hoisted(() => vi.fn(async () => ({ status: 200, data: { data: { results: [
  { id: 1, ida: 'AF-1', name: 'Filter', quantity: { on_hand: 41, on_po: 42, on_so: 43 } }] } } })));
vi.mock('@/api/axios', () => ({ default: { get } }));
vi.mock('@/context/WindowManagerContext', () => ({ useWindowManager: () => ({ ensureWindow: vi.fn() }) }));
import ItemCard from '../ItemCard';

it('shows what is on hand, on purchase orders and on sales orders under their own names', async () => {
  render(<ItemCard ida="AF-1" anchorRect={new DOMRect(0, 0, 10, 10)} onClose={() => undefined} />);
  await screen.findByText('.on_hand');
  const beside = (label: string) => screen.getByText(label).nextElementSibling?.textContent;
  expect([beside('.on_hand'), beside('.on_po'), beside('.on_so')]).toEqual(['41', '42', '43']);
});
