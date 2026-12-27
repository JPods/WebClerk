/* LastChecked: 2026-08-30 | WhereUsed: WindowManager route resolution | WhoCreated: Unknown */
/* Routes for WindowManager — /:model catch-all renders databrowser */
/* Record pages (/{model}/:id) come from recordRoutes.tsx — shared with Router.tsx */
import React from "react";
import { Navigate, Route, Routes } from "react-router";
import { PageRoutes } from "./Routes";
import { recordRoutes } from "./recordRoutes";
import {
  UserProfiles,
  NotionTrackerPage,
  KanbanBoardDataPage,
} from "../pages/wrapperPage";
import DataBrowser from "../pages/admin/DataBrowser";
import DDCardDashboard from "../pages/Dashboard/DDCardDashboard";
import Placeholder from "../pages/Placeholder";

// Lazy imports — match Router.tsx to preserve code splitting
const DbForm = React.lazy(() => import("../components/common/DbForm"));
const AliceDashboard = React.lazy(() => import("../pages/admin/AliceDashboard"));
const AdminTools = React.lazy(() => import("../pages/admin/AdminTools"));
const PackingPageLazy = React.lazy(() => import("../apps/transactions/packing/PackingPage"));
const SelectListEditor = React.lazy(() => import("../pages/admin/SelectListEditor"));
const HelpDashboard = React.lazy(() => import("../pages/admin/HelpDashboard"));
const InventoryDashboard = React.lazy(() => import("../pages/admin/InventoryDashboard"));
const FlightSimConsole = React.lazy(() => import("../pages/admin/FlightSimConsole"));
const DefaultsConsole = React.lazy(() => import("../pages/admin/DefaultsConsole"));
const ConnectionConsole = React.lazy(() => import("../pages/admin/ConnectionConsole"));
const HeldDocuments = React.lazy(() => import("../pages/admin/HeldDocuments"));
const JournalizeReport = React.lazy(() => import("../pages/admin/JournalizeReport"));
const PeriodClose = React.lazy(() => import("../pages/admin/PeriodClose"));
const InventoryAdjust = React.lazy(() => import("../apps/products/pages/InventoryAdjust"));
const CycleCountMobile = React.lazy(() => import("../apps/products/pages/CycleCountMobile"));
const CustomPageLoader = React.lazy(() => import("./CustomPageLoader"));
const TokenBuilderPage = React.lazy(() => import("./TokenBuilderPage"));
const JsonTreeApplet = React.lazy(() => import("../pages/tools/JsonTreeApplet"));
const JsonSchemaReference = React.lazy(() => import("../pages/tools/JsonSchemaReference"));
const KanbanBoardPageLazy = React.lazy(() => import("../apps/utils/kanban/KanbanBoardPage"));
const UnifiedGanttPageLazy = React.lazy(() => import("../apps/utils/gantt/UnifiedGanttPage"));
const WeekSheetPageLazy = React.lazy(() => import("../pages/timesheet/WeekSheetPage"));
const ClockPageLazy = React.lazy(() => import("../components/clock/ClockPage"));
const WorkOrderWindowLazy = React.lazy(() => import("../apps/transactions/pages/WorkOrderWindow"));

// Static imports — lightweight or always-needed
import JsonViewer from "../pages/admin/JsonViewer";
import CommerceDashboard from "../pages/admin/CommerceDashboard";
import TeamDashboard from "../pages/admin/TeamDashboard";
import WhitelistTester from "../pages/tools/WhitelistTester";
import ParadePrint from "../pages/tools/ParadePrint";
import ParadeList from "../pages/tools/ParadeList";
import ParadeForm from "../pages/tools/ParadeForm";
import ParadeSetting from "../pages/tools/ParadeSetting";
import ParadeLayout from "../pages/tools/ParadeLayout";
import ParadeTest from "../pages/tools/ParadeTest";
import ParadeComponent from "../pages/tools/ParadeComponent";
import LayoutWorkbench from "../pages/tools/LayoutWorkbench";
import SelectListBrowser from "../pages/tools/SelectListBrowser";
import AgendaView from "../pages/admin/AgendaView";
import ApplyCash from "../apps/transactions/pages/ApplyCash";
import AllModelsWorkbench from "../apps/utils/scaffold/AllModelsWorkbench";
import TestDashboard from "../pages/admin/TestDashboard";
import ParadeOfReportsPage from "../pages/admin/ParadeOfReportsPage";
import ActionDailyDashboard from "../apps/common/components/panels/ActionDailyDashboard";

const S: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <React.Suspense fallback={<div style={{padding:40}}>Loading...</div>}>{children}</React.Suspense>
);

export const protectedRoutesConfig = [
  { path: "/", element: <DDCardDashboard dashboardName="sales" /> },
  { path: PageRoutes.dashboard, element: <DDCardDashboard dashboardName="sales" /> },
  { path: PageRoutes.profile, element: <UserProfiles /> },

  // User-facing: Contact
  { path: PageRoutes.coreContactList, element: <Navigate to="/contact" replace /> },
  { path: PageRoutes.coreContactDetail, element: <S><DbForm modelName="contact" /></S> },

  // User-facing: Customer
  { path: "/org/customer", element: <Navigate to="/customer" replace /> },
  { path: "/org/vendor", element: <Navigate to="/vendor" replace /> },
  { path: "/org/employee", element: <Navigate to="/employee" replace /> },
  { path: "/org/rep", element: <Navigate to="/rep" replace /> },
  { path: "/org/manufacturer", element: <Navigate to="/manufacturer" replace /> },
  { path: PageRoutes.customerList, element: <Navigate to="/customer" replace /> },
  { path: `${PageRoutes.customerDetail}/:id`, element: <S><DbForm modelName="customer" /></S> },
  { path: PageRoutes.customerAdd, element: <S><DbForm modelName="customer" /></S> },
  { path: `${PageRoutes.customerEdit}/:id`, element: <S><DbForm modelName="customer" /></S> },

  // User-facing: Actions
  { path: PageRoutes.actionList, element: <Navigate to="/action" replace /> },
  { path: PageRoutes.actionDetail, element: <Navigate to="/action" replace /> },

  // User-facing: Documents
  { path: PageRoutes.docs, element: <Placeholder title="Documents" /> },

  // User-facing: Products — app dashboard, lists via DataBrowser, detail via custom page
  { path: "/products", element: <DDCardDashboard dashboardName="products" /> },
  { path: PageRoutes.products, element: <Navigate to="/products" replace /> },
  { path: PageRoutes.productsItemList, element: <Navigate to="/item" replace /> },
  { path: PageRoutes.productsItemDetail, element: <S><DbForm modelName="item" /></S> },

  // User-facing: Transactions — app dashboard
  { path: "/transactions", element: <DDCardDashboard dashboardName="transactions" /> },

  // User-facing: Orgs — app dashboard
  { path: "/orgs", element: <DDCardDashboard dashboardName="orgs" /> },

  // User-facing: Operations — unified Accounting + Support + Sync
  { path: "/operations", element: <DDCardDashboard dashboardName="operations" /> },
  { path: "/administration", element: <DDCardDashboard dashboardName="operations" /> },
  { path: "/sync", element: <Navigate to="/operations?tab=sync" replace /> },
  { path: "/support", element: <Navigate to="/operations?tab=support" replace /> },
  { path: "/accounting", element: <DDCardDashboard dashboardName="accounting" /> },

  // User-facing: Transactions — lists via DataBrowser, details via custom pages
  { path: PageRoutes.transactionsQuoteList, element: <Navigate to="/quote" replace /> },
  { path: PageRoutes.transactionsQuoteDetail, element: <S><DbForm modelName="quote" /></S> },
  { path: PageRoutes.transactionsOrderList, element: <Navigate to="/order" replace /> },
  { path: PageRoutes.transactionsOrderDetail, element: <S><DbForm modelName="order" /></S> },
  { path: PageRoutes.transactionsInvoiceList, element: <Navigate to="/invoice" replace /> },
  { path: PageRoutes.transactionsInvoiceDetail, element: <S><DbForm modelName="invoice" /></S> },
  { path: PageRoutes.transactionsApplyCash, element: <ApplyCash /> },
  { path: PageRoutes.transactionsCashList, element: <Navigate to="/cash" replace /> },
  { path: PageRoutes.transactionsCashDetail, element: <S><DbForm modelName="cash" /></S> },
  { path: PageRoutes.transactionsPurchaseList, element: <Navigate to="/purchase" replace /> },
  { path: PageRoutes.transactionsPurchaseDetail, element: <S><DbForm modelName="purchase" /></S> },
  { path: PageRoutes.transactionsWorkOrderList, element: <Navigate to="/workorder" replace /> },
  { path: PageRoutes.transactionsWorkOrderDetail, element: <S><WorkOrderWindowLazy /></S> },
  { path: PageRoutes.transactionsReceiptList, element: <Navigate to="/receipt" replace /> },
  { path: PageRoutes.transactionsReceiptDetail, element: <S><DbForm modelName="receipt" /></S> },
  { path: PageRoutes.transactionsAdjustmentList, element: <Navigate to="/inventory-dashboard" replace /> },

  // Tools
  { path: PageRoutes.notionTracker, element: <NotionTrackerPage /> },
  { path: PageRoutes.kanbanBoard, element: <S><KanbanBoardPageLazy /></S> },
  { path: PageRoutes.kanbanBoardData, element: <KanbanBoardDataPage /> },
  { path: PageRoutes.gantt, element: <S><UnifiedGanttPageLazy /></S> },
  { path: PageRoutes.timesheet, element: <S><WeekSheetPageLazy /></S> },
  { path: PageRoutes.clock, element: <S><ClockPageLazy /></S> },
  { path: PageRoutes.packing, element: <S><PackingPageLazy /></S> },
  { path: PageRoutes.kanbanGantt, element: <Navigate to="/gantt" replace /> },
  { path: PageRoutes.svarGantt, element: <Navigate to="/gantt" replace /> },
  { path: PageRoutes.multiProjectGantt, element: <Navigate to="/gantt" replace /> },

  // Inventory tools — must be before /:model catch-all
  { path: "/inventory-adjust", element: <S><InventoryAdjust /></S> },
  { path: "/cycle-count", element: <S><CycleCountMobile /></S> },

  // Token builder
  { path: "/tokens", element: <S><TokenBuilderPage /></S> },
  { path: "/tokens/:model", element: <S><TokenBuilderPage /></S> },

  // Custom user pages
  { path: "/custom/:page", element: <S><CustomPageLoader /></S> },

  // Legacy /db/ routes
  { path: "/db/:model", element: <DataBrowser /> },

  // /:model/:id = record detail pages (one list: recordRoutes.tsx)
  ...recordRoutes,
  // /td/:model/:id — alternate record route
  { path: "/td/:model/:id", element: <S><DbForm /></S> },

  // Report Parade — onboarding tool, walks through reports with sample data
  { path: "/parade", element: <ParadeOfReportsPage /> },

  // Admin tools — must be before /:model catch-all
  { path: PageRoutes.adminWorkbench, element: <DataBrowser /> },
  { path: PageRoutes.jsonViewer, element: <JsonViewer /> },
  { path: PageRoutes.commerceDashboard, element: <CommerceDashboard /> },
  { path: PageRoutes.flightSimulator, element: <S><FlightSimConsole /></S> },
  { path: PageRoutes.flightSim, element: <S><FlightSimConsole /></S> },
  { path: PageRoutes.flightSimInventory, element: <S><FlightSimConsole /></S> },
  { path: PageRoutes.defaults, element: <S><DefaultsConsole /></S> },
  // Both lists hold a page (this one resolves a window's element). Left out of this one, a page
  // falls to /:model and shows an empty database screen (found in the browser, 2026-11-30).
  { path: "/connection-console", element: <S><ConnectionConsole /></S> },
  { path: "/held-documents", element: <S><HeldDocuments /></S> },
  { path: PageRoutes.journalize, element: <S><JournalizeReport /></S> },
  { path: PageRoutes.periodClose, element: <S><PeriodClose /></S> },
  { path: PageRoutes.modelWorkbench, element: <AllModelsWorkbench /> },
  { path: PageRoutes.whitelist, element: <WhitelistTester /> },
  { path: PageRoutes.paradePrint, element: <ParadePrint /> },
  { path: PageRoutes.paradeList, element: <ParadeList /> },
  { path: PageRoutes.paradeForm, element: <ParadeForm /> },
  { path: PageRoutes.paradeSetting, element: <ParadeSetting /> },
  { path: PageRoutes.paradeLayout, element: <ParadeLayout /> },
  { path: PageRoutes.paradeTest, element: <ParadeTest /> },
  { path: PageRoutes.paradeComponent, element: <ParadeComponent /> },
  { path: PageRoutes.layoutWorkbench, element: <LayoutWorkbench /> },
  { path: PageRoutes.selectLists, element: <SelectListBrowser /> },
  { path: PageRoutes.agenda, element: <AgendaView /> },
  { path: "/json-tree", element: <S><JsonTreeApplet /></S> },
  { path: "/json-schema", element: <S><JsonSchemaReference /></S> },
  { path: "/alice-dashboard", element: <S><AliceDashboard /></S> },
  { path: "/admin-tools", element: <S><AdminTools /></S> },
  { path: "/select-lists", element: <S><SelectListEditor /></S> },
  { path: "/help", element: <S><HelpDashboard /></S> },
  { path: "/test-dashboard", element: <TestDashboard /> },
  { path: "/inventory-dashboard", element: <S><InventoryDashboard /></S> },
  { path: "/action-dashboard", element: <ActionDailyDashboard /> },
  { path: "/submit-bonus", element: <Placeholder title="Submit for Bonus" /> },
  { path: PageRoutes.coreApiLogList, element: <Navigate to="/apilog" replace /> },
  { path: PageRoutes.coreUserActivityDashboard, element: <Navigate to="/agenda" replace /> },
  { path: PageRoutes.coreTeamDashboard, element: <TeamDashboard /> },

  // Placeholders
  { path: "/core/audit/list", element: <Placeholder title="Core Audit" /> },
  { path: "/core/notification/list", element: <Placeholder title="Notifications" /> },
  { path: "/core/pending/list", element: <Placeholder title="Pending Items" /> },

  // /:model catch-all — MUST be last, any model renders databrowser
  { path: "/:model", element: <DataBrowser /> },
];

export const resolveWindowElement = (path: string) => {
  const cleanPath = path.split("?")[0];
  // Check exact paths first, then parameterized. Prevents /:model catch-all
  // from swallowing /alice-dashboard, /help, /test-dashboard, etc.
  const exact = protectedRoutesConfig.find((r) =>
    r.path && !r.path.includes(":") && r.path === cleanPath
  );
  if (exact) return exact.element;
  const paramMatch = protectedRoutesConfig.find((r) => {
    if (!r.path?.includes(":")) return false;
    const base = r.path.split(":")[0];
    return cleanPath.startsWith(base) && cleanPath.length > base.length;
  });
  if (!paramMatch?.path) return null;
  // The window's own route: its useParams() reads its path, not the browser's. Without it a
  // window behind a newly opened one read the new window's id (2026-10-30: a contact's panels
  // asked for contact/<the phone's id> and showed 404).
  return (
    <Routes location={path}>
      <Route path={paramMatch.path} element={paramMatch.element} />
    </Routes>
  );
};
