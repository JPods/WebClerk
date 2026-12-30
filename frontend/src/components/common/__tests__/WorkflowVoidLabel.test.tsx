// @vitest-environment jsdom
// package~void_label: the server tells a person "open the package and choose Workflow, Void label" (Q872), and the
// Workflow list had no package entries at all (2026-12-29). The package's record page (/package/<id>, DbForm) and the
// list's pane both draw this menu.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { Provider } from 'react-redux';
import { configureStore } from '@reduxjs/toolkit';
import { MemoryRouter } from 'react-router-dom';

const { post } = vi.hoisted(() => ({ post: vi.fn() }));
vi.mock('@/api/axios', () => ({ default: { post }, authClient: {} }));
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({ hasModelAccess: () => true }) }));

import WorkflowSelect from '../WorkflowSelect';
import { recordRoutes } from '@/routes/recordRoutes';

const toast = vi.fn();
const open = (label: unknown, user: Record<string, unknown> = { role: 'warehouse' }, more: Record<string, unknown> = {}) => {
  const store = configureStore({ reducer: { auth: () => ({ user }), toast: (state: unknown = null, action: any) => { if (action.type === 'toast/showToast') toast(action.payload); return state; } } });
  render(<MemoryRouter><Provider store={store}><WorkflowSelect modelName="package" record={{ id: 7, ida: 'PKG-7', label }} {...more} /></Provider></MemoryRouter>);
  return screen.queryAllByRole('option').map((o) => (o as HTMLOptionElement).textContent).filter((t) => t === 'Void label');
};
const choose = () => fireEvent.change(screen.getByRole('combobox'), { target: { value: 'void_label' } });
afterEach(() => { cleanup(); vi.restoreAllMocks(); post.mockReset(); toast.mockReset(); });

describe('Workflow, Void label on a package', () => {
  it('a package has a record page, which is where the menu is drawn', () => {
    expect(recordRoutes.map((r) => r.path)).toContain('/package/:id');
  });
  it.each(['requested', 'bought'])('is offered while the label is %s', (state) => {
    expect(open({ state })).toEqual(['Void label']);
  });
  it.each([[{ state: 'voided' }], [{ state: 'none' }], [{}], [null], [undefined]])('is not offered on a label that does not stand (%j)', (label) => {
    expect(open(label)).toEqual([]);
  });
  it.each([['admin', true], ['accounting', true], ['sales', true], ['production', true], ['warehouse', true], ['support', true],
    ['agent', true], ['rep', false], ['customer', false]])('%s: offered %s (access.OPERATIONS_ROLES)', (role, offered) => {
    expect(open({ state: 'bought' }, { role }).length === 1).toBe(offered);
  });
  it('asks why in the words the server uses, sends the reason, reloads and says Label voided', async () => {
    const asked = vi.spyOn(window, 'prompt').mockReturnValue(" voided on the carrier's site ");
    post.mockResolvedValue({ data: { data: { result: { package_id: 7, label_state: 'voided', asked_carrier: false } } } });
    const onRefresh = vi.fn();
    open({ state: 'bought' }, { role: 'warehouse' }, { onRefresh });
    choose();
    await waitFor(() => expect(post).toHaveBeenCalledWith('/wcapi/package/7/void_label/', { reason: "voided on the carrier's site" }));
    expect(asked.mock.calls[0][0]).toBe("Why is this label void? For example: voided on the carrier's site, refund requested. "
      + 'The reason is kept on the package with your name and the time.');
    await waitFor(() => expect(onRefresh).toHaveBeenCalled());
    expect(toast).toHaveBeenCalledWith({ message: 'Label voided.', type: 'success' });
  });
  it('says the carrier voided it when the carrier was asked', async () => {
    vi.spyOn(window, 'prompt').mockReturnValue('customer canceled');
    post.mockResolvedValue({ data: { data: { result: { package_id: 7, label_state: 'voided', asked_carrier: true } } } });
    open({ state: 'requested' });
    choose();
    await waitFor(() => expect(toast).toHaveBeenCalledWith({ message: 'Label voided by the carrier.', type: 'success' }));
  });
  it.each([null, '', '   '])('sends nothing when the prompt is canceled or left empty (%j)', async (answer) => {
    const asked = vi.spyOn(window, 'prompt').mockReturnValue(answer);
    open({ state: 'bought' });
    choose();
    await waitFor(() => expect(asked).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 20));
    expect(post).not.toHaveBeenCalled();
    expect(toast).not.toHaveBeenCalledWith(expect.objectContaining({ type: 'success' }));
  });
  it("shows the server's sentence when the carrier says no", async () => {
    vi.spyOn(window, 'prompt').mockReturnValue('why');
    const sentence = 'UPS did not void the label of package PKG-7 (1Z999). Nothing was changed. Void it with the carrier, or ask them why it cannot be voided.';
    post.mockRejectedValue({ response: { status: 409, data: { message: sentence, error: { code: 'label_not_voided' } } } });
    const onRefresh = vi.fn();
    open({ state: 'bought' }, { role: 'warehouse' }, { onRefresh });
    choose();
    await waitFor(() => expect(toast).toHaveBeenCalledWith({ message: sentence, type: 'error' }));
    expect(onRefresh).not.toHaveBeenCalled();
  });
});
