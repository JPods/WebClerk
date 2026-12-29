import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({ getRecord: vi.fn(), getRecords: vi.fn(), searchItems: vi.fn(), wcapiSave: vi.fn() }));
vi.mock('@/api/wcapi', () => ({ ...api, newRecord: vi.fn(), readService: vi.fn(), runCommand: vi.fn() }));
vi.mock('react-redux', () => ({ useDispatch: () => vi.fn() }));

import WorkOrderWindow from '../WorkOrderWindow';

const open = () => render(<MemoryRouter><WorkOrderWindow recordId={7} /></MemoryRouter>);

describe('WorkOrderWindow, a negative workorder (Bill, Q840)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.getRecord.mockResolvedValue({ id: 7, ida: 'WO-7', kind: 'production', status: 'planned' });
    api.getRecords.mockResolvedValue({ results: [] });
    api.searchItems.mockResolvedValue({ results: [{ id: 3, ida: 'BIKE', name: 'Bike' }] });
    api.wcapiSave.mockResolvedValue({});
  });

  it('sends a build of -10 as -10', async () => {
    open();
    fireEvent.change(await screen.findByPlaceholderText(/Add an item/), { target: { value: 'BIKE' } });
    fireEvent.click(await screen.findByText(/BIKE — Bike/));
    fireEvent.change(screen.getAllByRole('spinbutton')[0], { target: { value: '-10' } });
    fireEvent.click(screen.getByText('Save lines'));
    await waitFor(() => expect(api.wcapiSave).toHaveBeenCalled());
    const [, body] = api.wcapiSave.mock.calls[0];
    expect(body.lines[0]).toMatchObject({ line_type: 'build', quantity: { active: -10 } });
  });

  it('shows which way each line goes, and what each unit left at', async () => {
    api.getRecords.mockResolvedValue({ results: [
      { id: 1, line_type: 'build', item: { ida: 'BIKE' }, quantity: { active: -10 }, events: [{ qty: -10, consumed: { cost: 318 } }] },
      { id: 2, line_type: 'consume', item: { ida: 'SEAT' }, quantity: { active: 10 }, events: [{ qty: 10, consumed: { cost: -50 } }] }] });
    open();
    expect(await screen.findByText('− build')).toBeTruthy();
    expect(screen.getByText('+ consume')).toBeTruthy();
    expect(screen.getByText('31.80')).toBeTruthy();
    expect(screen.getByText('5.00')).toBeTruthy();
  });
});
