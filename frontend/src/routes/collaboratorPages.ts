/**
 * The pages a vendor's or a manufacturer's login opens beside its portal console.
 *
 * Bill, 2026-12-30: "Reps, vendors, manufacturers should only see Projects and actions where they are listed in
 * refs.links... These can display in Kanban and Gantt. We want to collaborate with outside contributors." The server
 * gives each only the projects and Actions that list its organization or its contact. A rep is in the staff app and has
 * both pages on its side menu; a vendor and a manufacturer are portal logins, which routes/PrivateRoute keeps out of
 * the staff app, so both pages sent them back to /portal (browser walk 2026-12-31, defect 34). This is the one list
 * of what PrivateRoute lets them open; every other address of the staff app still goes to /portal.
 *
 * A record's own page (/project/<id>, /action/<id>) is not here: it is drawn from the model's definition, a Setting,
 * and a portal login reads no Setting (backend access.OPEN_READ_MODELS).
 */
import { PageRoutes } from './Routes';

export const COLLABORATOR_ROLES = ['vendor', 'manufacturer'];

/** Kanban, Gantt, and the address Kanban's own "Multi-Project" link names, which only leads to Gantt. */
export const COLLABORATOR_PAGES = [PageRoutes.kanbanBoard, PageRoutes.gantt, PageRoutes.multiProjectGantt];

interface Login { is_portal?: boolean; role?: string; roles?: string[] }

export const isCollaborator = (user: Login | null | undefined): boolean =>
  user?.is_portal === true && [user.role, ...(user.roles || [])].some(r => !!r && COLLABORATOR_ROLES.includes(r));

export const collaboratorMayOpen = (user: Login | null | undefined, pathname: string): boolean =>
  isCollaborator(user) && COLLABORATOR_PAGES.includes(pathname.replace(/\/+$/, ''));
