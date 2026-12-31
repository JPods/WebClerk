/**
 * PortalDashboard — role-aware landing page for portal users (customer/vendor/rep).
 *
 * The backend's inject_role_filters ensures each role only receives their own data.
 * This component renders a dashboard tailored to the user's portal role.
 */
import ValueLabel from '@/components/common/ValueLabel';
import React, { useEffect, useState } from 'react';
import { useAppSelector } from '../../store/hooks';
import { getRecords } from '../../api/wcapi';
import { formatCurrency } from '@/utils/stringUtils';
import { logout } from '../../api/auth';
import { DemoEmailButton } from '../../components/common/DemoEmail';
import CustomerConsole from '../Portal/CustomerConsole';
import AssigneeConsole from '../Portal/AssigneeConsole';
import { NOT_AVAILABLE, given, sumGiven } from '@/utils/given';
import { Link } from 'react-router-dom';
import { isCollaborator } from '@/routes/collaboratorPages';
import { PageRoutes } from '@/routes/Routes';

interface PortalCard {
  title: string;
  value: string | number;
  subtitle?: string;
  link?: string;
}

interface PortalRecord {
  id: number;
  ida?: string;
  status?: string | null;
  totals?: { total?: number; balance?: number; cash_state?: string };
  dt_created?: string;
  company?: string;
  display_name?: string;
  name?: string;
  quantity?: {
    on_hand?: number;
    available?: number;
    min?: number;
    max?: number;
    on_po?: number;
  };
  [key: string]: any;
}

/* ── helpers ── */
const fmt = (n?: number) => formatCurrency(given(n));

/** How many of a model's documents are open: the server says which are (Q833). */
const openCount = (model: 'order' | 'purchase'): Promise<number | undefined> =>
  getRecords(model, { open_documents: true, limit: 1 }).then(r => given(r?.total), () => undefined);

const statusColor = (s?: string | null) => {
  if (!s) return 'var(--color-gray-400)';
  const lc = s.toLowerCase();
  if (lc === 'open' || lc === 'active') return 'var(--color-brand-500)';
  if (lc === 'shipped' || lc === 'complete' || lc === 'paid') return 'var(--color-success-500)';
  if (lc === 'overdue' || lc === 'past_due') return 'var(--color-error-500)';
  return 'var(--color-gray-500)';
};

/* ── kanban indicator ── */
const KanbanBar: React.FC<{ qty: number; min: number; max: number }> = ({ qty, min, max }) => {
  const range = max - min || 1;
  const pct = Math.max(0, Math.min(100, ((qty - min) / range) * 100));
  let color = 'var(--color-success-500)';
  if (qty <= min) color = 'var(--color-error-500)';
  else if (pct < 30) color = 'var(--color-warning-500)';
  return (
    <div className="wc-kanban-bar">
      <div className="wc-kanban-fill" style={{ width: `${pct}%`, backgroundColor: color }} />
      <span className="wc-kanban-label">{qty} (min {min} / max {max})</span>
    </div>
  );
};

/** An item's stock against its minimum and maximum: a bar when all three came, else the count, else nothing. */
const Level: React.FC<{ record: PortalRecord }> = ({ record }) => {
  const [qty, min, max] = [given(record.quantity?.on_hand), given(record.quantity?.min), given(record.quantity?.max)];
  if (qty === undefined) return null;
  return min !== undefined && min > 0 && max !== undefined ? <KanbanBar qty={qty} min={min} max={max} /> : <>{qty}</>;
};

/* ── record list ── */
const RecordList: React.FC<{
  title: string;
  records: PortalRecord[];
  columns: { key: string; label: string; num?: boolean; render?: (r: PortalRecord) => React.ReactNode }[];
  onRowClick?: (r: PortalRecord) => void;
}> = ({ title, records, columns, onRowClick }) => (
  <div className="wc-portal-section">
    <h3 className="wc-portal-section-title">{title}</h3>
    {records.length === 0 ? (
      <p className="wc-portal-empty">No records</p>
    ) : (
      <table className="wc-portal-table" data-wc="portal-table">
        <thead>
          <tr>{columns.map(c => <th key={c.key} className={c.num ? 'wc-num' : undefined}>{c.label}</th>)}</tr>
        </thead>
        <tbody>
          {records.map(r => (
            <tr key={r.id} onClick={() => onRowClick?.(r)} className={onRowClick ? 'wc-clickable' : ''}>
              {columns.map(c => (
                <td key={c.key} className={c.num ? 'wc-num' : undefined}>{c.render ? c.render(r) : String(r[c.key] ?? '')}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    )}
  </div>
);

/* ── summary cards ── */
const SummaryCards: React.FC<{ cards: PortalCard[] }> = ({ cards }) => (
  <div className="wc-portal-cards">
    {cards.map((c, i) => (
      <div key={i} className="wc-portal-card">
        <div className="wc-portal-card-title">{c.title}</div>
        <div className="wc-portal-card-value">{c.value}</div>
        {c.subtitle && <div className="wc-portal-card-subtitle">{c.subtitle}</div>}
      </div>
    ))}
  </div>
);

/* ── vendor dashboard ── */
const VendorDashboard: React.FC = () => {
  const [items, setItems] = useState<PortalRecord[]>([]);
  const [purchases, setPurchases] = useState<PortalRecord[]>([]);
  const [purchaseTotal, setPurchaseTotal] = useState<number | undefined>();
  const [openPurchases, setOpenPurchases] = useState<number | undefined>();
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    Promise.all([
      getRecords('item', { limit: 50, sort: 'ida' }),
      getRecords('purchase', { limit: 20, sort: '-dt_created' }),
      openCount('purchase'),
    ]).then(([i, p, open]) => {
      setItems(i?.results || []);
      setPurchases(p?.results || []);
      setPurchaseTotal(given(p?.total));
      setOpenPurchases(open);
    }).finally(() => setLoading(false));
  }, []);

  if (loading) return <div className="wc-portal-loading">Loading...</div>;

  const belowMin = items.filter(i => {
    const qty = given(i.quantity?.on_hand);
    const min = given(i.quantity?.min);
    return qty !== undefined && min !== undefined && min > 0 && qty <= min;
  });
  // A manufacturer is sent no quantities: with none, nothing is known to be stocked.
  const levelsKnown = items.every(i => given(i.quantity?.on_hand) !== undefined);

  return (
    <>
      <SummaryCards cards={[
        { title: 'Items Supplied', value: items.length },
        levelsKnown
          ? { title: 'Below Min', value: belowMin.length, subtitle: belowMin.length > 0 ? 'Needs replenishment' : 'All stocked' }
          : { title: 'Below Min', value: NOT_AVAILABLE },
        { title: 'Open POs', value: openPurchases ?? NOT_AVAILABLE },
        { title: 'Total POs', value: purchaseTotal ?? NOT_AVAILABLE },
      ]} />
      {belowMin.length > 0 && (
        <RecordList
          title="Items Below Minimum — Needs Replenishment"
          records={belowMin}
          columns={[
            { key: 'ida', label: 'sku' },
            { key: 'name', label: 'item' },
            { key: 'kanban', label: 'inventory level', render: r => <Level record={r} /> },
            { key: 'on_po', label: 'on po', num: true, render: r => given(r.quantity?.on_po) },
          ]}
        />
      )}
      <RecordList
        title="All Supplied Items"
        records={items}
        columns={[
          { key: 'ida', label: 'sku' },
          { key: 'name', label: 'item' },
          { key: 'kanban', label: 'inventory level', render: r => <Level record={r} /> },
        ]}
      />
      <RecordList
        title="Recent Purchase Orders"
        records={purchases.slice(0, 10)}
        columns={[
          { key: 'ida', label: 'PO #' },
          { key: 'status', label: 'status', render: r => <span style={{ color: statusColor(r.status) }}><ValueLabel model="purchase" field="status" value={r.status} /></span> },
          { key: 'total', label: 'total', num: true, render: r => fmt(r.totals?.total) },
          { key: 'dt_created', label: 'date', render: r => r.dt_created ? new Date(r.dt_created).toLocaleDateString() : '' },
        ]}
      />
    </>
  );
};

/* ── rep dashboard ── */
const RepDashboard: React.FC = () => {
  const [orders, setOrders] = useState<PortalRecord[]>([]);
  const [orderTotal, setOrderTotal] = useState<number | undefined>();
  const [openOrders, setOpenOrders] = useState<number | undefined>();
  const [customers, setCustomers] = useState<PortalRecord[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    Promise.all([
      getRecords('order', { limit: 20, sort: '-dt_created' }),
      getRecords('customer', { limit: 50, sort: 'company' }),
      openCount('order'),
    ]).then(([o, c, open]) => {
      setOrders(o?.results || []);
      setOrderTotal(given(o?.total));
      setOpenOrders(open);
      setCustomers(c?.results || []);
    }).finally(() => setLoading(false));
  }, []);

  if (loading) return <div className="wc-portal-loading">Loading...</div>;

  // Aggregate of server-provided envelope values — no server-side aggregate available
  const totalSales = sumGiven(orders.map(o => o.totals?.total));

  return (
    <>
      <SummaryCards cards={[
        { title: 'My Customers', value: customers.length },
        { title: 'Open Orders', value: openOrders ?? NOT_AVAILABLE },
        { title: 'Total Sales', value: totalSales === undefined ? NOT_AVAILABLE : fmt(totalSales) },
        { title: 'Total Orders', value: orderTotal ?? NOT_AVAILABLE },
      ]} />
      <RecordList
        title="My Customers"
        records={customers}
        columns={[
          { key: 'company', label: 'company' },
          { key: 'ida', label: 'Account #' },
        ]}
      />
      <RecordList
        title="Recent Orders"
        records={orders.slice(0, 10)}
        columns={[
          { key: 'ida', label: 'Order #' },
          { key: 'status', label: 'status', render: r => <span style={{ color: statusColor(r.status) }}><ValueLabel model="order" field="status" value={r.status} /></span> },
          { key: 'total', label: 'total', num: true, render: r => fmt(r.totals?.total) },
          { key: 'dt_created', label: 'date', render: r => r.dt_created ? new Date(r.dt_created).toLocaleDateString() : '' },
        ]}
      />
    </>
  );
};

/* ── main portal dashboard ── */
const PortalDashboard: React.FC = () => {
  const user = useAppSelector(s => s.auth.user);
  const roles = user?.roles || [];

  const portalRole = roles.find(r =>
    ['customer', 'buyer', 'vendor', 'manufacturer', 'rep', 'assignee'].includes(r)
  );

  return (
    <div className="wc-portal-dashboard">
      <div className="wc-portal-header">
        <div>
          <h2>Welcome, {user?.name_first || 'User'}</h2>
          {user?.company && <span className="wc-portal-company">{user.company}</span>}
        </div>
        <DemoEmailButton className="wc-console-link" />
        <button type="button" className="wc-console-link"
                onClick={() => { logout().catch(() => undefined).finally(() => { window.location.href = '/login'; }); }}>
          Sign out
        </button>
      </div>
      {/* A vendor and a manufacturer work with the company on the projects and Actions that list them
          (Bill, 2026-12-30); the two pages that show them are opened from here (routes/collaboratorPages). */}
      {isCollaborator(user) && (
        <nav className="wc-portal-pages" aria-label="Projects and Actions">
          <span>The projects and Actions that list you:</span>
          <Link className="wc-console-link" to={PageRoutes.kanbanBoard}>Kanban</Link>
          <Link className="wc-console-link" to={PageRoutes.gantt}>Gantt</Link>
        </nav>
      )}
      {(portalRole === 'customer' || portalRole === 'buyer') && <CustomerConsole />}
      {portalRole === 'assignee' && <AssigneeConsole />}
      {portalRole === 'vendor' || portalRole === 'manufacturer' ? <VendorDashboard /> : null}
      {portalRole === 'rep' && <RepDashboard />}
      {!portalRole && (
        <p className="wc-portal-empty">No portal role assigned. Contact your administrator.</p>
      )}
    </div>
  );
};

export default PortalDashboard;
