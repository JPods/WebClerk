import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({ getRecord: vi.fn(), getRecords: vi.fn(), searchItems: vi.fn(), wcapiSave: vi.fn() }));
vi.mock('@/api/wcapi', () => ({ ...api, newRecord: vi.fn(), readService: vi.fn(), runCommand: vi.fn() }));
vi.mock('react-redux', () => ({ useDispatch: () => vi.fn() }));

import WorkOrderWindow from '../WorkOrderWindow';

it('sends a build of -10 as typed, for the server to refuse, and not as 10 (Bill, Q847)', async () => {
  api.getRecord.mockResolvedValue({ id: 7, ida: 'WO-7', kind: 'production', status: 'planned' });
  api.getRecords.mockResolvedValue({ results: [] });
  api.searchItems.mockResolvedValue({ results: [{ id: 3, ida: 'BIKE', name: 'Bike' }] });
  api.wcapiSave.mockResolvedValue({});
  render(<MemoryRouter><WorkOrderWindow recordId={7} /></MemoryRouter>);
  fireEvent.change(await screen.findByPlaceholderText(/Add an item/), { target: { value: 'BIKE' } });
  fireEvent.click(await screen.findByText(/BIKE — Bike/));
  fireEvent.change(screen.getAllByRole('spinbutton')[0], { target: { value: '-10' } });
  fireEvent.click(screen.getByText('Save lines'));
  await waitFor(() => expect(api.wcapiSave).toHaveBeenCalled());
  expect(api.wcapiSave.mock.calls[0][1].lines[0]).toMatchObject({ line_type: 'build', quantity: { active: -10 } });
});
