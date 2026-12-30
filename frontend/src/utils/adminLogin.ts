/** The admin and the superuser, by the login's own role (the server's access.is_admin). It decides
 *  what a screen shows; the server decides what is done. */
export interface Login { is_superuser?: boolean; role?: string | null }

export const isAdminLogin = (user: Login | null | undefined): boolean =>
  !!user && (!!user.is_superuser || user.role === 'admin');

/** Accounting, an admin or the superuser: who the server lets move applied money and post to the journal
 *  (access.ACCOUNTING_ROLES). */
export const isAccountingLogin = (user: Login | null | undefined): boolean =>
  isAdminLogin(user) || user?.role === 'accounting';

/** The company's employees (access.EMPLOYEE_ROLES): who reads the agents' messages (manage_view AGENT_INBOX_ACTIONS).
 *  Not a rep, an agent or a portal role. */
export const isEmployeeLogin = (user: Login | null | undefined): boolean =>
  !!user && (!!user.is_superuser
    || ['superuser', 'admin', 'accounting', 'sales', 'production', 'warehouse', 'support'].includes(user.role ?? ''));

/** Operations: the employees and an agent, who run inventory, fulfillment and production commands
 *  (access.OPERATIONS_ROLES). Not a rep, never a portal role. */
export const isOperationsLogin = (user: Login | null | undefined): boolean =>
  isEmployeeLogin(user) || user?.role === 'agent';

/** Who charges a customer's card (access.CARD_CHARGE_ROLES; Bill, 2026-12-28, Q813): accounting, admin, sales and support. A
 *  refund is accounting's and admin's. */
export const isCardChargeLogin = (user: Login | null | undefined): boolean =>
  isAccountingLogin(user) || user?.role === 'sales' || user?.role === 'support';
