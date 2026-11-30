import { describe, it, expect } from 'vitest';
import { issueBody } from '../SerialIssueDialog';

describe('serial Issue dialog body (Bill, 2026-11-29)', () => {
  it('needs a customer; sends the invoice only when chosen; warranty defaults to 12', () => {
    expect(issueBody(null, 5, 12)).toBeNull();
    expect(issueBody(3, null, 24)).toEqual({ customer_id: 3, warranty_months: 24 });
    expect(issueBody(3, 9, 0)).toEqual({ customer_id: 3, invoice_id: 9, warranty_months: 12 });
  });
});
