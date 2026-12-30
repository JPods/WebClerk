// `/gl_journal/<id>` answered "404 Page not found" (browser pass m21, defect 20): a GL row opened only by double-click,
// in a panel beside the list, so a link to one, or a reload of it, led nowhere. It has a record page as gl_account does.
import { describe, expect, it, vi } from 'vitest';

vi.mock('../components/common/DbForm', () => ({ default: () => null }));

import { DETAIL_MODELS, recordRoutes } from './recordRoutes';

describe('record pages', () => {
  it('a GL row has one', () => {
    expect(DETAIL_MODELS).toContain('gl_journal');
    expect(recordRoutes.map((r) => r.path)).toContain('/gl_journal/:id');
  });
  it('each model has one page', () => {
    const paths = recordRoutes.map((r) => r.path);
    expect(new Set(paths).size).toBe(paths.length);
  });
});
