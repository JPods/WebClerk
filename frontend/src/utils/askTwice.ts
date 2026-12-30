/** A delete asks twice (project rule): the question, then the warning that it cannot be undone. True when both are
 *  answered OK. One helper, so a list's Delete Selected and a record page's Delete ask the same way. */
export function askTwice(what: string, permanently: string): boolean {
  return confirm(`Delete ${what}?`) && confirm(`CONFIRM: Permanently delete ${permanently}. This cannot be undone.`);
}
