/**
 * The pages that need no login, yet are a tab of the staff app for the staff (Bill, 2027-01-01: "the JSON page should
 * retain the WebClerk 3.0 title bar at the top"). Router.tsx puts them with the signed-in pages; routes/PrivateRoute
 * decides, once the session is known: in the app's own window for staff, the page alone for a visitor or a portal login.
 */
import type { RootState } from '@/store';

const OPEN_PAGES = ['/json-tree'];

export const isOpenPage = (pathname: string): boolean => OPEN_PAGES.includes(pathname.replace(/\/+$/, ''));

/** Signed in, the session confirmed, and not a portal login: the staff app's title bar, tabs and side menu are theirs. */
export const inStaffApp = ({ isLoading, isAuthenticated, user }: RootState['auth']): boolean =>
  !isLoading && isAuthenticated && !user?.is_portal;
