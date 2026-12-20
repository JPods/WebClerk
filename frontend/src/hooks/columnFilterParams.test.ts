import { describe, expect, it } from 'vitest';
import { columnFilterParams } from './useDataBrowser';

describe('columnFilterParams', () => {
  it('sends each column flat, as the server takes it: never one nested "filters" parameter', () => {
    expect(columnFilterParams({ purpose: 'audit', action: 'upd' }, {}))
      .toEqual({ purpose__icontains: 'audit', action__icontains: 'upd' });
  });
  it('names a leaf of an envelope by its key path', () => {
    expect(columnFilterParams({ 'company.name': 'Bea', 'emails[0].email': 'x@' }, {}))
      .toEqual({ company__name__icontains: 'Bea', emails__0__email__icontains: 'x@' });
  });
  it('matches a picked option exactly; a select with no options is typed text', () => {
    expect(columnFilterParams({ status: 'open', kind: 'pa' },
      { status: { type: 'select', options: [{ value: 'open' }] }, kind: { type: 'select' } }))
      .toEqual({ status__exact: 'open', kind__icontains: 'pa' });
  });
  it('leaves out a blank box', () => {
    expect(columnFilterParams({ purpose: '  ' }, {})).toEqual({});
  });
});
