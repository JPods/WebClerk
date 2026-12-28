/** The screens are served at the root of their own address. The shipped nginx file serves them there
 *  (backend/tools/deploy/nginx/webclerk3.conf), PORTAL_URL is refused with a path (backend/common/portal_address.py),
 *  and this is the one place the build is told so. Built for another path, every page is blank: the page opens and
 *  asks for its files where nothing serves them. So a build or a dev server asked for another path stops. */
import type { Plugin } from "vite";

export const SERVED_AT = "/";

export function servedAtTheRoot(env: Record<string, string>): Plugin {
  return {
    name: "webclerk-served-at-the-root",
    configResolved(config) {
      const asked = [["VITE_BASE_PATH", env.VITE_BASE_PATH], ["--base", config.base]]
        .find(([, path]) => path !== undefined && path !== SERVED_AT);
      if (asked) {
        throw new Error(`${asked[0]} is "${asked[1]}", but WebClerk's screens are served at the root of their own address (${SERVED_AT}), `
          + "and built for another path every page would be blank. Take it out of the command, the environment and frontend/.env*.");
      }
    },
  };
}
