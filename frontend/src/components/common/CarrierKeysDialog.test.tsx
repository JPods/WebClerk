import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import CarrierKeysDialog, { typedKeys } from './CarrierKeysDialog';
import { ACTION_CONFIGS } from './WorkflowSelect';

describe('CarrierKeysDialog', () => {
  it('sends only what was typed', async () => {
    const onKeep = vi.fn();
    render(<CarrierKeysDialog onCancel={() => {}} onKeep={onKeep} load={async () => ({
      status: 'draft', developer_portal: '', keys: [
        { name: 'client_id', label: 'Client ID', needed: true, set: true },
        { name: 'client_secret', label: 'Client secret', needed: true, set: false }] })} />);
    const box = await screen.findByLabelText(/Client secret/);
    expect((screen.getByText('Keep keys') as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(box, { target: { value: ' typed ' } });
    fireEvent.click(screen.getByText('Keep keys'));
    expect(onKeep).toHaveBeenCalledWith({ client_secret: 'typed' });
  });
  it('has nothing to send when every box is blank', () => expect(typedKeys({ client_id: '  ' })).toBeNull());
  it('is offered to an owner or admin, on a carrier Connection only', () => {
    const offered = ACTION_CONFIGS.connection[0].when!;
    const ups = { config: { carrier_code: 'ups' } };
    expect(offered(ups, { role: 'admin' })).toBe(true);
    expect(offered(ups, { is_superuser: true })).toBe(true);
    expect(offered(ups, { role: 'agent' })).toBe(false);
    expect(offered(ups)).toBe(false);
    expect(offered({ config: { channel: 'smtp' } }, { role: 'admin' })).toBe(false);
  });
});
