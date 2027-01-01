/* LastChecked: 2026-03-14 | WhereUsed: TODO(wc3-schema-audit) | WhoCreated: Unknown */
import React, { useEffect } from "react";
import { Link, Navigate, useLocation } from "react-router-dom";
import { SidebarProvider, useSidebar } from "../context/SidebarContext";
import AppSidebar from "../layout/AppSidebar";
import Backdrop from "../layout/Backdrop";
import { useAppSelector } from "../store/hooks";
import MacTopBar from "../layout/MacTopBar";
import MacWindowChrome from "../layout/MacWindowChrome";
import { useWindowManager } from "../context/WindowManagerContext";
import { PageRoutes } from "./Routes";
import { resolveWindowElement } from "./protectedRoutesConfig";
import NotFoundPage from "../pages/NotFoundPage";
import LoadingSpinner from "@/components/common/LoadingSpinner";
import ZoneTooltip from "@/components/common/ZoneTooltip";
import { fetchBootstrap } from "@/store/slices/companySlice";
import { useDispatch } from "react-redux";
import type { AppDispatch } from "@/store";
import { inStaffApp, isOpenPage } from "./openPages";
import { collaboratorMayOpen } from "./collaboratorPages";

const titleMap: Array<{ prefix: string; title: string }> = [
  { prefix: PageRoutes.dashboard, title: 'Dashboard' },
  { prefix: '/kanban', title: 'Kanban Board' },
  { prefix: '/core/contact', title: 'Contacts' },
  { prefix: '/core/report', title: 'Reports' },
  { prefix: '/core/setting', title: 'Settings' },
  { prefix: '/core/template', title: 'Templates' },
  { prefix: '/core/actions', title: 'Actions' },
  { prefix: '/accounts', title: 'Accounts' },
  { prefix: '/communications', title: 'Communications' },
  { prefix: '/docs', title: 'Docs' },
  { prefix: '/org', title: 'Organizations' },
  { prefix: '/products', title: 'Products' },
  { prefix: '/transactions', title: 'Transactions' },
  { prefix: '/databrowser', title: 'databrowser' },
  { prefix: '/admin-wb', title: 'databrowser' },
  { prefix: '/whitelist', title: 'Whitelist Tester' },
  { prefix: '/json-tree', title: 'JSON' },
];

const deriveTitle = (path: string) => {
  const match = titleMap.find((t) => path.startsWith(t.prefix));
  if (match) return match.title;
  return path === '/' ? 'Login' : path;
};

const AppLayout: React.FC = () => {
  const { isLoading, isAuthenticated } = useAppSelector((state) => state.auth);
  const { ensureWindow, windows, activePath, skipAutoCreateForPathRef } = useWindowManager();
  const { isExpanded, isHovered, isMobileOpen, isVisible, toggleVisibility } = useSidebar();
  const location = useLocation();
  const appDispatch = useDispatch<AppDispatch>();

  // Load company bootstrap on auth
  useEffect(() => {
    if (isAuthenticated) appDispatch(fetchBootstrap());
  }, [isAuthenticated, appDispatch]);

  useEffect(() => {
    // If ensureWindow was just called explicitly (e.g. from a panel Add button),
    // it already created the window. Skip to avoid a duplicate from the auto-create.
    if (skipAutoCreateForPathRef.current === location.pathname) {
      skipAutoCreateForPathRef.current = null;
      return;
    }
    // Keep the query: a link's ?id= / ?view= / filters reach the page it opens.
    ensureWindow(location.pathname + location.search, deriveTitle(location.pathname));
    // eslint-disable-next-line react-hooks/exhaustive-deps -- a new window per path, not per query change
  }, [location.pathname, ensureWindow, skipAutoCreateForPathRef]);

  // Show loading while auth state is being determined
  if (isLoading) {
    return <div className="flex justify-center items-center h-screen"><LoadingSpinner size="lg" label="Loading..." /></div>;
  }

  // Redirect if not authenticated (rely on Redux state, not localStorage directly)
  if (!isAuthenticated) return <Navigate to="/login" replace />;

  // A page shown inside a frame (a parade's stop) is the page alone: no top bar, no sidebar. So is
  // the clock on a phone, where the bars are wider than the screen.
  const framed = typeof window !== 'undefined' && (window.self !== window.top
    || (location.pathname === PageRoutes.clock && window.matchMedia('(max-width: 640px)').matches));
  const sidebarWidth = !framed && isVisible
    ? (isExpanded || isHovered || isMobileOpen ? 200 : 52)
    : 0;

  return (
    <div className="relative min-h-screen" style={{ backgroundColor: 'var(--wc-bg)', color: 'var(--wc-text)' }}>
      <ZoneTooltip />
      {!framed && <MacTopBar activePath={activePath || ""} />}
      <div className={`relative ${framed ? 'h-screen' : 'h-[calc(100vh-40px)]'}`}>
        {!framed && <AppSidebar />}
        {!framed && <Backdrop />}

        {!framed && !isVisible && (
          <button
            className="fixed left-1 top-[52px] z-180 rounded-r border border-l-0 p-1.5 transition-colors"
            style={{ borderColor: 'var(--wc-border)', backgroundColor: 'var(--wc-surface)', color: 'var(--wc-text-muted)' }}
            onClick={toggleVisibility}
            title="Show navigation"
          >
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M9 18l6-6-6-6"/></svg>
          </button>
        )}

        <div
          className="absolute inset-0 overflow-auto"
          style={{ paddingLeft: `${sidebarWidth}px` }}
        >
          <div className="relative isolate h-full w-full">
            {/* Drawn in the order they were opened and stacked by number, never moved: React starts a moved page's
                effects again (StrictMode), and the record it read again replaced what was typed (live test 2027-01-01). */}
            {windows
              .map((w, idx) => ({ w, idx }))
              .filter(({ w }) => !w.minimized)
              .sort((a, b) => a.w.openedAt - b.w.openedAt)
              .map(({ w, idx }) => (
                <div key={w.openedAt}>
                  <MacWindowChrome
                    stack={idx + 1}
                    path={w.path}
                    title={deriveTitle(w.path)}
                    x={w.x ?? idx * 24}
                    y={w.y ?? idx * 24}
                    maximized={w.maximized}
                    isActive={w.path === activePath}
                  >
                    {resolveWindowElement(w.path) ?? <NotFoundPage />}
                  </MacWindowChrome>
                </div>
              ))}
          </div>
        </div>
      </div>
    </div>
  );
};

/** Kanban or Gantt for a vendor's or a manufacturer's login: the page alone, with the way back to its portal
 *  console. No side menu, no top bar and no windows: those are the staff app's. The bootstrap is what the company
 *  publishes to the login's role, as on /portal. */
const CollaboratorPage: React.FC = () => {
  const location = useLocation();
  const appDispatch = useDispatch<AppDispatch>();
  useEffect(() => { appDispatch(fetchBootstrap()); }, [appDispatch]);
  return (
    <div className="wc-app wc-collaborator-page">
      <nav className="wc-collaborator-nav" aria-label="Portal pages">
        <Link className="wc-console-link" to="/portal">Portal</Link>
        <Link className="wc-console-link" to={PageRoutes.kanbanBoard}>Kanban</Link>
        <Link className="wc-console-link" to={PageRoutes.gantt}>Gantt</Link>
      </nav>
      {resolveWindowElement(location.pathname + location.search)}
    </div>
  );
};

const PrivateRoute: React.FC = () => {
  const auth = useAppSelector((state) => state.auth);
  const { isLoading, isAuthenticated, user } = auth;
  const { pathname } = useLocation();
  
  // Show loading while auth state is being initialized
  if (isLoading) {
    return <div className="flex justify-center items-center h-screen"><LoadingSpinner size="lg" label="Loading..." /></div>;
  }
  
  // An open page is a tab of the staff app for staff, and the page alone for everyone else (openPages). Keyed by
  // person: what one left in it is not the next one's to see.
  if (isOpenPage(pathname) && !inStaffApp(auth)) {
    return <React.Fragment key={user?.id ?? 'nobody'}>{resolveWindowElement(pathname)}</React.Fragment>;
  }

  // Once loading is done, check authentication
  if (!isAuthenticated) {
    return <Navigate to="/login" replace />;
  }

  // Customers and vendors never enter the staff app: their console is /portal
  // (Bill, 2026-09-28). The server refuses them the data regardless. A vendor and a manufacturer
  // open Kanban and Gantt, alone, for the projects and Actions that list them (collaboratorPages).
  if (user?.is_portal) {
    return collaboratorMayOpen(user, pathname) ? <CollaboratorPage /> : <Navigate to="/portal" replace />;
  }
  
  return (
    <SidebarProvider>
      <AppLayout />
    </SidebarProvider>
  );
};

export default PrivateRoute;


// const LayoutContent: React.FC = () => {
//   const { isExpanded, isHovered, isMobileOpen } = useSidebar();

//   return (
//     <div className="min-h-screen xl:flex">
//       <div>
//         <AppSidebar />
//         <Backdrop />
//       </div>
//       <div
//         className={`flex-1 transition-all duration-300 ease-in-out ${
//           isExpanded || isHovered ? "lg:ml-[290px]" : "lg:ml-[90px]"
//         } ${isMobileOpen ? "ml-0" : ""}`}
//       >
//         <AppHeader />
//         <div className="p-4 mx-auto max-w-(--breakpoint-2xl) md:p-6">
//           <Outlet />
//         </div>
//       </div>
//     </div>
//   );
// };

// const AppLayout: React.FC = () => {
//   return (
//     <SidebarProvider>
//       <LayoutContent />
//     </SidebarProvider>
//   );
// };