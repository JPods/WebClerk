import { describe, expect, it, vi } from 'vitest';

const get = vi.fn();
vi.mock('@/api/axios', () => ({ default: { get: (...a: unknown[]) => get(...a), post: vi.fn() } }));
vi.mock('@/api/wcapi', () => ({
  getRecords: vi.fn(), getRecord: vi.fn(), saveRecord: vi.fn(), deleteRecord: vi.fn(), createRecord: vi.fn(),
  refusedFrom: vi.fn(),
}));

import { fetchGatewayConfig } from '../cashApi';

describe('fetchGatewayConfig', () => {
  it('reads the gateway answer from the envelope the server sends', async () => {
    // What GET /wcapi/cash/gateway-config/ answers (backend tests/test_card_connection.py reads the same level).
    get.mockResolvedValue({ data: { status: 'success', code: 200, message: '', error: null,
      data: { environment_key: 'env-key', test_mode: false, why_not: '', currency: 'USD' } } });
    const config = await fetchGatewayConfig();
    expect(get).toHaveBeenCalledWith('/wcapi/cash/gateway-config/');
    expect(config.environment_key).toBe('env-key');
    expect(config.test_mode).toBe(false);
  });
});
