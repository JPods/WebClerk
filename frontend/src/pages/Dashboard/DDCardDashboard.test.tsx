/** The dashboard draws the cards the server offers this login and asks for no other: the server leaves
 *  out of the Setting a card on a model the role does not view (dd_card_metrics.offered). */
import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';

const { getRecords } = vi.hoisted(() => ({ getRecords: vi.fn() }));
vi.mock('@/api/wcapi', () => ({ getRecords }));
vi.mock('react-router-dom', () => ({ Link: ({ children }: any) => <a>{children}</a>, useParams: () => ({}), useNavigate: () => () => {}, useLocation: () => ({ pathname: '/dashboard' }) }));
vi.mock('react-redux', () => ({ useSelector: () => ({ role: 'rep' }), useDispatch: () => () => {} }));
vi.mock('@/store/hooks', () => ({ useAppSelector: () => ({ role: 'rep' }) }));
vi.mock('@/context/WindowManagerContext', () => ({ useWindowManager: () => ({ openWindow: () => {} }) }));
vi.mock('@/components/common/DDCard', () => ({ default: ({ model, config }: any) => <p>{`${model}: ${config.metrics.map((m: any) => m.label).join()}`}</p> }));
vi.mock('@/pages/admin/DataBrowser', () => ({ default: () => null }));
import DDCardDashboard from './DDCardDashboard';

afterEach(cleanup);

it('a card the server left out is not drawn, and the others keep their order', async () => {
  getRecords.mockResolvedValue({ results: [{ config: {
    cards: { order: { label: 'Orders', metrics: [{ label: 'Count' }, { label: 'Value' }] }, customer: { label: 'Customers', metrics: [] } },
    dashboards: { sales: { label: 'Sales', rows: [['order', 'customer', 'cash', 'rep']] } } } }] });
  const { container } = render(<DDCardDashboard dashboardName="sales" />);
  await screen.findByText('order: Count,Value');
  expect([...container.querySelectorAll('p')].map((p) => p.textContent)).toEqual(['order: Count,Value', 'customer: ']);
});
