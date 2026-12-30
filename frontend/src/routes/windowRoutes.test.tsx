/**
 * A window is drawn by resolveWindowElement, not by Router.tsx. A route with an optional part
 * (/transactions/work-order/detail/:id?) opened without it fell to the /:model catch-all and drew nothing:
 * the side menu's "Inventory Adjustment" opened a blank window (scrub F1, 2026-12-29).
 */
import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, useParams } from 'react-router';

vi.mock('../pages/admin/DataBrowser', () => ({ default: () => <div>databrowser</div> }));
vi.mock('../pages/Dashboard/DDCardDashboard', () => ({ default: () => <div>dashboard</div> }));
vi.mock('../apps/transactions/pages/WorkOrderWindow', () => {
  const WorkOrderWindow = () => <div>{`workorder window ${useParams().id ?? 'new'}`}</div>;
  return { default: WorkOrderWindow };
});

import { resolveWindowElement } from './protectedRoutesConfig';

const drawn = (path: string) => render(
  <MemoryRouter initialEntries={['/somewhere-else']}>
    <React.Suspense fallback={null}>{resolveWindowElement(path)}</React.Suspense>
  </MemoryRouter>);

describe('the window a path opens', () => {
  it('draws the workorder window where a workorder is started, with no id', async () => {
    drawn('/transactions/work-order/detail');
    expect(await screen.findByText('workorder window new')).toBeTruthy();
  });

  it('still draws it with an id, which the window reads from its own path', async () => {
    drawn('/transactions/work-order/detail/41');
    expect(await screen.findByText('workorder window 41')).toBeTruthy();
  });

  it('leaves a model name to the list, and an exact page to itself', async () => {
    drawn('/invoice?status=open');
    expect(await screen.findByText('databrowser')).toBeTruthy();
    expect(resolveWindowElement('/no/such/page/here')).toBeNull();
  });
});
