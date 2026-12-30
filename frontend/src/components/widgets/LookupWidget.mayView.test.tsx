// @vitest-environment jsdom
// A rep's quote form asked for the terms record on every page and was answered 400 (browser pass m21, defect 17): the
// lookup read a model the login does not view. It now asks only for a model the login views; the value stands for
// itself, as it does when a read is refused.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';

const { getRecord, getRecords, access } = vi.hoisted(() => ({
  getRecord: vi.fn(), getRecords: vi.fn(), access: { views: true, loading: false } }));
vi.mock('@/api/wcapi', () => ({ getRecord, getRecords }));
vi.mock('@/hooks/useAddOrg', () => ({ ORGS: [], useAddOrg: () => () => undefined }));
vi.mock('@/context/PermissionsContext', () => ({ useMayView: () => ({ mayView: () => access.views, loading: access.loading }) }));

import { LookupWidget } from './LookupWidget';

const show = (props: Record<string, unknown>) =>
  render(<LookupWidget name="terms" value="N30" onChange={() => undefined} model="term" valueField="ida" mode="print" {...props} />);
afterEach(() => { cleanup(); getRecord.mockReset(); getRecords.mockReset(); access.views = true; access.loading = false; });

describe('a lookup of a model', () => {
  it('the login views: reads the record and shows its name', async () => {
    getRecords.mockResolvedValue({ results: [{ id: 3, ida: 'N30', name: 'Net 30' }] });
    show({});
    await waitFor(() => expect(screen.getByText('Net 30')).toBeTruthy());
    expect(getRecords).toHaveBeenCalledWith('term', { ida: 'N30', limit: 1 });
  });
  it('the login does not view: asks nothing and shows the value', async () => {
    access.views = false;
    show({});
    await waitFor(() => expect(screen.getByText('N30')).toBeTruthy());
    expect(getRecords).not.toHaveBeenCalled();
  });
  it('by id, the login does not view: asks nothing and shows the number', async () => {
    access.views = false;
    show({ model: 'rep', valueField: 'id', value: 5502, name: 'rep_id' });
    await waitFor(() => expect(screen.getByText('#5502')).toBeTruthy());
    expect(getRecord).not.toHaveBeenCalled();
  });
  it('waits until the access is known before it asks', () => {
    access.loading = true;
    show({});
    expect(getRecords).not.toHaveBeenCalled();
  });
});
