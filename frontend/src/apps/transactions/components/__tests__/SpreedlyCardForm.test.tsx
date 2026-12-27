import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

const SERVER_SAYS = 'Card payments are not set up: no Spreedly Connection is in use. (the server\'s words)';
vi.mock('react-redux', () => ({ useDispatch: () => vi.fn() }));
vi.mock('../../models/cash/services/cashApi', () => ({
  fetchGatewayConfig: () => Promise.resolve({ environment_key: '', test_mode: true, why_not: SERVER_SAYS, currency: 'USD' }),
  processGatewayCash: vi.fn(),
}));

import SpreedlyCardForm from '../SpreedlyCardForm';

describe('SpreedlyCardForm', () => {
  it('shows the server\'s own words when cards cannot be taken, and no card fields', async () => {
    const { container } = render(<SpreedlyCardForm invoiceId={1} amount={10} />);
    expect(await screen.findByText(SERVER_SAYS)).toBeTruthy();
    expect(screen.queryByText(/not configured/i)).toBeNull();
    expect(container.querySelector('#spreedly-number')).toBeNull();
  });
});
