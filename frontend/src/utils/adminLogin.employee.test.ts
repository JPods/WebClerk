// A rep's every page asked for the agents' messages and was answered 403 role_required (browser pass m21, defect 17):
// they are the employees' to read (backend manage_view AGENT_INBOX_ACTIONS), so only an employee's pages ask.
import { describe, expect, it } from 'vitest';
import { isEmployeeLogin } from './adminLogin';

describe('isEmployeeLogin', () => {
  it.each(['superuser', 'admin', 'accounting', 'sales', 'production', 'warehouse', 'support'])('%s is an employee', (role) => {
    expect(isEmployeeLogin({ role })).toBe(true);
  });
  it.each(['rep', 'agent', 'customer', 'vendor', 'buyer', 'user', ''])('%s is not', (role) => {
    expect(isEmployeeLogin({ role })).toBe(false);
  });
  it('nobody signed in is not', () => {
    expect(isEmployeeLogin(null)).toBe(false);
    expect(isEmployeeLogin(undefined)).toBe(false);
  });
});
