/* LastChecked: 2026-08-02 | WhereUsed: App root | WhoCreated: Claude */
import React from "react";
import { BrowserRouter, Routes, Route, Navigate, useLocation, useParams } from "react-router-dom";
import { WindowManagerNavigationSync } from "../context/WindowManagerContext";
import { DataSetBadge } from '../components/DataSetBadge';
import { AiHelpWidget } from '../components/AiHelpWidget';
import { IssueReporter } from '../components/IssueReporter';
import RunningClocks from '../components/clock/RunningClocks';
import { PageRoutes } from './Routes';
import { useAppSelector } from "../store/hooks";
import PrivateRoute from "./PrivateRoute";
import { inStaffApp, isOpenPage } from "./openPages";
import PortalRoute from "./PortalRoute";
import { recordRoutes } from "./recordRoutes";
import { ScrollToTop, Toster } from "../components/wrapper";
import { DemoEmailPanel } from "../components/common/DemoEmail";
import { UnsentEmailsPanel } from "../components/common/UnsentEmails";
import { SignIn, SignUp, UserProfiles } from "../pages/wrapperPage";
import DataBrowser from "../pages/admin/DataBrowser";
import NotFoundPage from "../pages/NotFoundPage";
import AcceptInvitation from "../pages/AuthPages/AcceptInvitation";
import ForgotPassword from "../pages/AuthPages/ForgotPassword";
import DDCardDashboard from "../pages/Dashboard/DDCardDashboard";

const DbForm = React.lazy(() => import("../components/common/DbForm"));
const ShoppingCart = React.lazy(() => import("../apps/transactions/components/ShoppingCart"));
const AliceDashboard = React.lazy(() => import("../pages/admin/AliceDashboard"));
const AdminTools = React.lazy(() => import("../pages/admin/AdminTools"));
const HelpDashboard = React.lazy(() => import("../pages/admin/HelpDashboard"));
const InventoryDashboard = React.lazy(() => import("../pages/admin/InventoryDashboard"));
const KanbanBoardPage = React.lazy(() => import("../apps/utils/kanban/KanbanBoardPage"));
const UnifiedGanttPage = React.lazy(() => import("../apps/utils/gantt/UnifiedGanttPage"));
const WeekSheetPage = React.lazy(() => import("../pages/timesheet/WeekSheetPage"));
const ClockPage = React.lazy(() => import("../components/clock/ClockPage"));
const JsonSchemaReference = React.lazy(() => import("../pages/tools/JsonSchemaReference"));
const WorkOrderWindow = React.lazy(() => import("../apps/transactions/pages/WorkOrderWindow"));
const ApplyCash = React.lazy(() => import("../apps/transactions/pages/ApplyCash"));
const PackingPage = React.lazy(() => import("../apps/transactions/packing/PackingPage"));
const CycleCountMobile = React.lazy(() => import("../apps/products/pages/CycleCountMobile"));
const CustomPageLoader = React.lazy(() => import("./CustomPageLoader"));
const TokenBuilderPage = React.lazy(() => import("./TokenBuilderPage"));
const FlightSimConsole = React.lazy(() => import("../pages/admin/FlightSimConsole"));
const DefaultsConsole = React.lazy(() => import("../pages/admin/DefaultsConsole"));
const ConnectionConsole = React.lazy(() => import("../pages/admin/ConnectionConsole"));
const HeldDocuments = React.lazy(() => import("../pages/admin/HeldDocuments"));
const JournalizeReport = React.lazy(() => import("../pages/admin/JournalizeReport"));
const PeriodClose = React.lazy(() => import("../pages/admin/PeriodClose"));
const ParadeOfReportsPage = React.lazy(() => import("../pages/admin/ParadeOfReportsPage"));
const ParadeComponent = React.lazy(() => import("../pages/tools/ParadeComponent"));
const LayoutWorkbench = React.lazy(() => import("../pages/tools/LayoutWorkbench"));
const SelectListEditor = React.lazy(() => import("../pages/admin/SelectListEditor"));
const Onboarding = React.lazy(() => import("../pages/Onboarding"));


const S: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <React.Suspense fallback={<div style={{padding:40}}>Loading...</div>}>{children}</React.Suspense>
);

/** Redirect legacy nested paths to flat /{model}/{id} */
const MODEL_ALIASES: Record<string, string> = {
  'purchase-order': 'purchase', 'work-order': 'workorder',
  'actions': 'action', 'contacts': 'contact',
};
function AliasRedirect() {
  const params = useParams();
  const model = MODEL_ALIASES[params.model || ''] || params.model?.replace(/-/g, '_');
  return <Navigate to={`/${model}/${params.id}`} replace />;
}

/** Redirect portal users to /portal, employees to /dashboard */
const HomeRedirect: React.FC = () => {
  // Read from localStorage to avoid flash — Redux may still be loading
  try {
    const raw = localStorage.getItem('userProfile');
    if (raw) {
      const u = JSON.parse(raw);
      if (u.is_portal) return <Navigate to="/portal" replace />;
    }
  } catch { /* ignore */ }
  return <Navigate to="/dashboard" replace />;
};

/** Floating widgets — hidden on an open page shown alone (openPages) and in a page shown inside a
 *  frame (a parade's stop: the page alone; the parade around it has them). */
const FloatingWidgets: React.FC = () => {
  const { pathname } = useLocation();
  const auth = useAppSelector((s) => s.auth);
  const person = auth.user?.id;
  if (isOpenPage(pathname) && !inStaffApp(auth)) return null;
  if (window.self !== window.top) return null;
  // the clock on a phone is the clock alone: the round buttons would cover its own
  if (pathname === PageRoutes.clock && window.matchMedia('(max-width: 640px)').matches) return <RunningClocks showList={false} />;
  // One set per person: an issue half typed, or a talk with Alice, is not the next person's to read.
  return <React.Fragment key={person ?? 'nobody'}>
    <DataSetBadge position="bottom-right" showDetails />
    <AiHelpWidget position="bottom-right" />
    <IssueReporter />
    <RunningClocks showList={pathname !== PageRoutes.clock} />
  </React.Fragment>;
};

const Router: React.FC = () => {
  return (
    <BrowserRouter basename={import.meta.env.BASE_URL}>
      <WindowManagerNavigationSync />
      <ScrollToTop />
      <Toster />
      <UnsentEmailsPanel />
      <DemoEmailPanel />
      <FloatingWidgets />
      <Routes>
        {/* Public */}
        <Route path="/login" element={<SignIn />} />
        <Route path="/signin" element={<SignIn />} />
        <Route path="/register" element={<SignUp />} />
        {/* An invited contact chooses a password (the emailed link) */}
        <Route path="/accept" element={<AcceptInvitation />} />
        <Route path="/reset-password" element={<ForgotPassword />} />
        <Route path="/cart" element={<S><ShoppingCart items={[]} onUpdateQuantity={() => {}} onRemoveItem={() => {}} onCheckout={() => {}} onContinueShopping={() => {}} /></S>} />
        <Route path="/json-schema" element={<S><JsonSchemaReference /></S>} />
        <Route path="/setup" element={<S><Onboarding /></S>} />

        {/* Customer and vendor console — its own page, outside the staff app */}
        <Route path="/portal" element={<PortalRoute />} />

        {/* Protected, and the open pages PrivateRoute lets a visitor see (openPages: /json-tree) */}
        <Route element={<PrivateRoute />}>
          <Route index element={<HomeRedirect />} />
          <Route path="dashboard" element={<DDCardDashboard dashboardName="sales" />} />
          <Route path="browser" element={<DataBrowser />} />
          <Route path="profile" element={<UserProfiles />} />
          <Route path="json-tree" element={null} />
          <Route path="alice-dashboard" element={<S><AliceDashboard /></S>} />
          <Route path="admin-tools" element={<S><AdminTools /></S>} />
          <Route path="select-lists" element={<S><SelectListEditor /></S>} />
          <Route path="help" element={<S><HelpDashboard /></S>} />
          <Route path="products" element={<DDCardDashboard dashboardName="products" />} />
          <Route path="orgs" element={<DDCardDashboard dashboardName="orgs" />} />
          <Route path="transactions" element={<DDCardDashboard dashboardName="transactions" />} />
          <Route path="operations" element={<DDCardDashboard dashboardName="operations" />} />
          <Route path="administration" element={<DDCardDashboard dashboardName="operations" />} />
          <Route path="inventory-dashboard" element={<S><InventoryDashboard /></S>} />
          <Route path="transactions/apply-cash" element={<S><ApplyCash /></S>} />
          <Route path="cycle-count" element={<S><CycleCountMobile /></S>} />
          {/* page-designer removed — grapesjs dependency eliminated */}
          <Route path="databrowser" element={<DataBrowser />} />
          <Route path="admin-wb" element={<Navigate to="/databrowser" replace />} />
          <Route path="kanban" element={<S><KanbanBoardPage /></S>} />
          <Route path="gantt" element={<S><UnifiedGanttPage /></S>} />
          <Route path="timesheet" element={<S><WeekSheetPage /></S>} />
          <Route path="clock" element={<S><ClockPage /></S>} />
          <Route path="packing" element={<S><PackingPage /></S>} />
          <Route path="flight-simulator" element={<S><FlightSimConsole /></S>} />
          <Route path="defaults" element={<S><DefaultsConsole /></S>} />
          <Route path="connection-console" element={<S><ConnectionConsole /></S>} />
          <Route path="held-documents" element={<S><HeldDocuments /></S>} />
          <Route path="journalize/:model" element={<S><JournalizeReport /></S>} />
          <Route path="period-close" element={<S><PeriodClose /></S>} />
          <Route path="flight-sim" element={<S><FlightSimConsole /></S>} />
          <Route path="flight-sim/inventory" element={<S><FlightSimConsole /></S>} />
          <Route path="parade" element={<S><ParadeOfReportsPage /></S>} />
          <Route path="parade-component" element={<S><ParadeComponent /></S>} />
          <Route path="layout-workbench" element={<S><LayoutWorkbench /></S>} />

          {/* Legacy /db/ routes — keep working for bookmarks */}
          <Route path="db/:model" element={<DataBrowser />} />

          {/* /:model/:id — universal flat record route (one list: recordRoutes.tsx) */}
          {recordRoutes.map(r => <Route key={r.path} path={r.path.slice(1)} element={r.element} />)}
          {/* /td/:model/:id — alternate record route */}
          <Route path="td/:model/:id" element={<S><DbForm /></S>} />

          {/* Where a workorder is started: a count, an inventory adjustment or a build */}
          <Route path="transactions/work-order/detail" element={<S><WorkOrderWindow /></S>} />
          {/* Legacy nested paths → redirect to flat /{model}/{id} */}
          <Route path="transactions/:model/detail/:id" element={<AliasRedirect />} />
          <Route path="org/:model/detail/:id" element={<AliasRedirect />} />
          <Route path="products/:model/detail/:id" element={<AliasRedirect />} />
          <Route path="accounts/:model/detail/:id" element={<AliasRedirect />} />
          <Route path="communications/:model/detail/:id" element={<AliasRedirect />} />
          <Route path="core/:model/detail/:id" element={<AliasRedirect />} />
          <Route path="docs/:model/detail/:id" element={<AliasRedirect />} />

          {/* Token builder — {{field.path}} clipboard tool */}
          <Route path="tokens" element={<TokenBuilderPage />} />
          <Route path="tokens/:model" element={<TokenBuilderPage />} />

          {/* Custom user pages — registered via Report records */}
          <Route path="custom/:page" element={<S><CustomPageLoader /></S>} />

          {/* /:model — any model name → DataBrowser list */}
          <Route path=":model" element={<DataBrowser />} />
        </Route>

        <Route path="*" element={<NotFoundPage />} />
      </Routes>
    </BrowserRouter>
  );
};

export default Router;
