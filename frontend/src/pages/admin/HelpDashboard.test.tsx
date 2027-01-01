/** The Help Center links only to pages that hold what the words promise (Bill, 2027-01-01). */
import { expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

vi.mock('@/api/wcapi', async (real) => ({ ...(await real<object>()), getRecords: async () => ({ results: [] }) }));
import HelpDashboard from './HelpDashboard';

it('keeps Videos, sends API Documentation to the readmes, and offers no page that does not exist', async () => {
  render(<MemoryRouter><HelpDashboard /></MemoryRouter>);
  fireEvent.click(await screen.findByText(/WCHQ \(/));
  const links = screen.getAllByRole('link').map((a) => a.getAttribute('href'));
  expect(links).toEqual(['https://webclerk.net/videos.html', 'https://webclerk.net/videos.html', 'https://www.webclerk.com/readmes/']);
  expect(screen.getByText('WebClerk API Documentation').parentElement!.querySelector('a')!.href).toBe('https://www.webclerk.com/readmes/');
  for (const gone of [/Groups/, /Data Services Catalog/, /MCP Server Templates/, /Community Layout/, /Forums/]) expect(screen.queryByText(gone)).toBeNull();
});
