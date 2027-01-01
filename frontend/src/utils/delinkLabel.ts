/** The Workflow command that takes a contact off its customer, vendor, manufacturer or rep (contact~delink), as the
 *  menu names it and as the contact's locked field says to use it. */
export const delinkLabel = (role: string): string => `Delink from ${role}`;
