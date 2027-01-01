/** The Action window of the Kanban and the Gantt offers Delete by the role's right, as the record's page does. */
import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, render } from '@testing-library/react';

const { may, given } = vi.hoisted(() => ({ may: { delete: false }, given: {} as any }));
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({ hasModelAccess: () => may.delete }) }));
vi.mock('@/api/wcapi', () => ({ deleteRecord: vi.fn() }));
vi.mock('../../../../../components/common/DynamicDetail', () => ({ DynamicDetail: () => null }));
vi.mock('../../../../../components/common/DetailToolbar', () => ({ DetailToolbar: (p: any) => { Object.assign(given, p); return null; } }));
import { ActionFloatingWindow } from './ActionFloatingWindow';

afterEach(cleanup);
it.each([true, false])('may delete: %s', (yes) => {
  may.delete = yes;
  render(<ActionFloatingWindow actionId="7" onClose={() => {}} />);
  expect(given.canDelete).toBe(yes);
});
