import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import ReportUses from '../ReportUses';

describe('ReportUses', () => {
  it('lists recent uses read-only, newest first, one record or a list', () => {
    render(<ReportUses record={{ config: { log: { count: 5 } }, metadata: { used: [
      { id: 7, ida: '1001-inv', who: { id: 2, name: 'Pat Printer' }, when: 1, count: 1, model: 'invoice', output: 'pdf' },
      { who: { id: 3, name: 'Lee' }, when: 2, count: 40, model: 'invoice', output: 'print' },
    ] } }} />);
    expect(screen.getByText('1001-inv')).toBeTruthy();
    expect(screen.getByText('Pat Printer')).toBeTruthy();
    expect(screen.getByText('invoice list')).toBeTruthy();
    expect(screen.getByText(/last 5/)).toBeTruthy();
    expect(document.querySelector('input, textarea, button')).toBeNull();
  });

  it('says when a report has not been used', () => {
    render(<ReportUses record={{ metadata: {} }} />);
    expect(screen.getByText('Not used yet.')).toBeTruthy();
  });
});
