/** The admin and the superuser, by the login's own role (the server's access.is_admin). It decides
 *  what a screen shows; the server decides what is done. */
export interface Login { is_superuser?: boolean; role?: string | null }

export const isAdminLogin = (user: Login | null | undefined): boolean =>
  !!user && (!!user.is_superuser || user.role === 'admin');

/** Accounting, an admin or the superuser: who the server lets move applied money and post to the journal
 *  (access.ACCOUNTING_ROLES). */
export const isAccountingLogin = (user: Login | null | undefined): boolean =>
  isAdminLogin(user) || user?.role === 'accounting';
