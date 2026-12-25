import { describe, expect, it } from 'vitest';
import { namedLayoutToWorkbench } from './useDataBrowser';

const layout = {
  active: { list: 'default' },
  list: {
    default: { columns: [{ field: 'ida' }, { field: 'message' }] },
    cleanup: { columns: [{ field: 'config.cleanup.record' }, { field: 'config.cleanup.was' }] },
  },
  detail: { default: { fields: ['ida'] } },
};
const fields = (ws: any) => (ws?.list || []).map((c: any) => c.field);

describe('namedLayoutToWorkbench — a list layout asked for by name (?layout=)', () => {
  it('shows the definition\'s own list when none is asked for', () => {
    expect(fields(namedLayoutToWorkbench(layout))).toEqual(['ida', 'message']);
    expect(fields(namedLayoutToWorkbench(layout, null))).toEqual(['ida', 'message']);
  });
  it('shows the named list when the definition has it', () => {
    expect(fields(namedLayoutToWorkbench(layout, 'cleanup'))).toEqual(['config.cleanup.record', 'config.cleanup.was']);
  });
  it('falls to the definition\'s own list for a name it does not have', () => {
    expect(fields(namedLayoutToWorkbench(layout, 'nosuch'))).toEqual(['ida', 'message']);
  });
  it('leaves the definition as it was: nothing is rewritten to show a named list', () => {
    const before = JSON.stringify(layout);
    namedLayoutToWorkbench(layout, 'cleanup');
    expect(JSON.stringify(layout)).toBe(before);
  });
});
