/** Every summary shows the planned and the no-journal documents, zero included, each a link (Q823). */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

const post = vi.fn();
vi.mock('@/api/axios', () => ({ default: { post: (...a: unknown[]) => post(...a) } }));
vi.mock('@/components/common/ValueLabel', () => ({ default: ({ value }: { value: string }) => <span>{value}</span> }));

import DDCard from './DDCard';
import HeldCounts from './HeldCounts';

afterEach(cleanup);

const COUNTS = [{ model: 'invoice', status: 'planned', count: 4, link: '/invoice?status__iexact=planned' },
                { model: 'invoice', status: 'no-journal', count: 0, link: '/invoice?status__iexact=no-journal' }];

describe('the planned and no-journal counts', () => {
  it('are links to their lists, a zero too', () => {
    render(<HeldCounts counts={COUNTS} />);
    expect(screen.getByText('planned').closest('a')?.getAttribute('href')).toBe('/invoice?status__iexact=planned');
    expect(screen.getByText('no-journal').closest('a')?.textContent).toBe('0 no-journal');
  });

  it('are on a dashboard card, beside its own link and not inside it', async () => {
    post.mockResolvedValue({ data: { data: { metrics: [], distribution: [], held_counts: COUNTS } } });
    render(<MemoryRouter><DDCard model="invoice" config={{ label: 'Invoices', link: '/invoice', metrics: [] }} /></MemoryRouter>);
    const link = (await screen.findByText('planned')).closest('a')!;
    expect(link.textContent).toBe('4 planned');
    expect(link.parentElement!.closest('a')).toBeNull();
  });
});
