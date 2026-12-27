import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

const callCommand = vi.fn();
vi.mock('@/components/common/WorkflowSelect', () => ({ callCommand: (...args: unknown[]) => callCommand(...args) }));
vi.mock('@/api/wcapi', () => ({ refusedFrom: (e: Error) => ({ message: e.message }) }));

import InsurancePanel from './InsurancePanel';

const shipped = { id: 5, status: 'shipped', costs: { insurance: 0 }, insurance: { insured: false, insured_value: 0, provider: '', policy: '', claim: {} } };
const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const save = () => act(async () => { fireEvent.click(screen.getByText('Save')); });

afterEach(cleanup);
beforeEach(() => { callCommand.mockReset(); });

it('insures a shipped package with only what was typed, and reads it again', async () => {
  const onSaved = vi.fn();
  callCommand.mockResolvedValue({ package_id: 5 });
  render(<InsurancePanel record={shipped} onSaved={onSaved} />);
  expect((screen.getByText('Save') as HTMLButtonElement).disabled).toBe(true);
  type('insured_value', '200'); type('provider', 'Shipsurance'); type('policy', 'P-7'); type('premium', '4.4');
  await save();
  expect(callCommand).toHaveBeenCalledWith('package', 5, 'insure', {
    insured: true, insured_value: 200, provider: 'Shipsurance', policy: 'P-7', premium: 4.4 });
  expect(onSaved).toHaveBeenCalledOnce();
});

it('records a claim later and shows a refusal in its own words', async () => {
  callCommand.mockRejectedValue(new Error('Package 1-b1 is not insured.'));
  render(<InsurancePanel record={shipped} onSaved={() => {}} />);
  type('number', 'C1'); type('dt_filed', '2026-12-27'); type('amount', '90');
  await save();
  expect(callCommand).toHaveBeenCalledWith('package', 5, 'insure', {
    claim: { number: 'C1', dt_filed: new Date(2026, 11, 27, 23, 59).getTime(), amount: 90 } });
  expect(screen.getByRole('status').textContent).toBe('Package 1-b1 is not insured.');
});
