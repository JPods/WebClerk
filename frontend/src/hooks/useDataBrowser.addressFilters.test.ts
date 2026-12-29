/** What a link's address asks of the list: a field with a lookup, and what a dashboard's count counted. */
import { describe, expect, it } from 'vitest';
import { addressFilters } from './useDataBrowser';

describe('the filters in a list address', () => {
  it('keep the count a dashboard link names, so the list shows those records only', () => {
    expect(addressFilters('?held_count=planned&dt_created__lte=5')).toEqual({ held_count: 'planned', dt_created__lte: '5' });
  });

  it('are not the model, the layout or the view', () => {
    expect(addressFilters('?model=cash&layout=cleanup&view=x')).toEqual({});
  });
});
