import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({ getRecord: vi.fn(), getRecords: vi.fn(), searchItems: vi.fn(), wcapiSave: vi.fn() }));
vi.mock('@/api/wcapi', () => ({ ...api, newRecord: vi.fn(), readService: vi.fn(), runCommand: vi.fn() }));
vi.mock('react-redux', () => ({ useDispatch: () => vi.fn() }));

vi.mock('@/components/common/DbForm', () => ({ default: (p: any) => <div>{`form ${p.formName} of ${p.modelName} ${p.recordId}`}</div> }));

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

it('shows an inventory adjustment by its own form of the definition (Bill, Q847)', async () => {
  api.getRecord.mockResolvedValue({ id: 8, ida: 'WO-8', kind: 'count', status: 'planned' });
  api.getRecords.mockResolvedValue({ results: [{ id: 1, line_type: 'restate' }] });
  render(<MemoryRouter><WorkOrderWindow recordId={8} /></MemoryRouter>);
  expect(await screen.findByText('form adjustment of workorder 8')).toBeTruthy();
});

it('starts one from an empty workorder', async () => {
  api.getRecord.mockResolvedValue({ id: 9, ida: 'WO-9', kind: 'count', status: 'planned' });
  api.getRecords.mockResolvedValue({ results: [] });
  render(<MemoryRouter><WorkOrderWindow recordId={9} /></MemoryRouter>);
  fireEvent.click(await screen.findByText('Make it an inventory adjustment'));
  expect(await screen.findByText('form adjustment of workorder 9')).toBeTruthy();
});
