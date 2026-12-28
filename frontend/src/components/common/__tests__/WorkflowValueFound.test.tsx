// @vitest-environment jsdom
// The Action on found stock with no cost sends accounting or an admin to Workflow, Value Found Stock on the item (Q797).
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { Provider } from 'react-redux';
import { configureStore } from '@reduxjs/toolkit';
import { MemoryRouter } from 'react-router-dom';

const { post } = vi.hoisted(() => ({ post: vi.fn() }));
vi.mock('@/api/axios', () => ({ default: { post }, authClient: {} }));
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({ hasModelAccess: () => true }) }));

import WorkflowSelect from '../WorkflowSelect';

const open = (role: string) => {
  render(<MemoryRouter><Provider store={configureStore({ reducer: { auth: () => ({ user: { role } }) } })}>
    <WorkflowSelect modelName="item" record={{ id: 7 }} /></Provider></MemoryRouter>);
  return screen.queryByRole('option', { name: 'Value Found Stock' });
};
const choose = () => fireEvent.change(screen.getByRole('combobox'), { target: { value: 'value_found' } });
afterEach(() => { cleanup(); vi.restoreAllMocks(); post.mockReset(); });

describe('Value Found Stock on an item', () => {
  it.each([['accounting', true], ['admin', true], ['sales', false], ['warehouse', false]])('%s: offered %s', (role, offered) => {
    expect(open(role) !== null).toBe(offered);
  });
  it('asks for the unit cost and sends it', async () => {
    vi.spyOn(window, 'prompt').mockReturnValue(' 6.25 ');
    post.mockResolvedValue({ data: { data: { result: { messages: [] } } } });
    open('accounting');
    choose();
    await waitFor(() => expect(post).toHaveBeenCalledWith('/wcapi/item/7/value_found/', { unit_cost: '6.25' }));
  });
  it.each([null, '  '])('sends nothing when the person answers %j', async (answer) => {
    const asked = vi.spyOn(window, 'prompt').mockReturnValue(answer);
    open('accounting');
    choose();
    await waitFor(() => expect(asked).toHaveBeenCalled());
    expect(post).not.toHaveBeenCalled();
  });
});
