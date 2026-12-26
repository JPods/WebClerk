import { describe, expect, it } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

describe('the list toolbar', () => {
  it('offers no button that does nothing', () => {
    // Browser pass 2026-12-26, defect 12: "Sort" was a button whose click did nothing. A list is
    // sorted by its column headers.
    const source = readFileSync(resolve(__dirname, 'DataBrowser.tsx'), 'utf8');
    expect(source).not.toMatch(/onClick=\{\(\)\s*=>\s*\{\s*\}\}/);
  });
});
