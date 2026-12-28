/** What the data is (live, demo, training, dev), for the label the screens show. One source: DATA_SET_KIND, where
 *  the server reads it (the environment, else backend/.env). It was said a second time in frontend/.env.production,
 *  which Vite prefers to .env.local, so every production build called its data live, the public demo's too.
 *  A missing or unknown kind stops the build and the dev server: there is no default. */
import fs from "node:fs";
import path from "node:path";

/** backend/apps/core/services/data_set.py KINDS (test_installer.py holds the two together). */
export const DATA_SET_KINDS = ["live", "demo", "training", "dev"];

/** A value as the server's reader (decouple) takes it: the environment, then the file; one pair of quotes off. */
function said(name: string, file: string, env: NodeJS.ProcessEnv): string | undefined {
  if (env[name] !== undefined) return env[name];
  if (!fs.existsSync(file)) return undefined;
  let value: string | undefined;
  for (const line of fs.readFileSync(file, "utf-8").split(/\r?\n/)) {
    const at = line.indexOf("=");
    if (at < 0 || line.trim().startsWith("#") || line.slice(0, at).trim() !== name) continue;
    value = line.slice(at + 1).trim().replace(/^(['"])(.*)\1$/, "$2");
  }
  return value;
}

export function readDataSet(frontendDir: string, env: NodeJS.ProcessEnv = process.env, frontendEnv: Record<string, string> = {}) {
  const file = path.resolve(frontendDir, "../backend/.env");
  const kind = (said("DATA_SET_KIND", file, env) ?? "").trim().toLowerCase();
  if (!DATA_SET_KINDS.includes(kind)) {
    throw new Error(`${kind ? `DATA_SET_KIND is "${kind}"` : "DATA_SET_KIND is not set"} in ${file}. The screens name the kind of data `
      + `the server holds: set DATA_SET_KIND there to one of ${DATA_SET_KINDS.join(", ")}.`);
  }
  // A line left from when the screens kept their own: harmless where it agrees, two answers where it does not.
  const old = frontendEnv.VITE_DATA_SET_KIND;
  if (old !== undefined && old.trim().toLowerCase() !== kind) {
    throw new Error(`VITE_DATA_SET_KIND says "${old}" and DATA_SET_KIND in ${file} says "${kind}". Only DATA_SET_KIND is read: `
      + "take the VITE_DATA_SET_KIND line out of frontend/.env.local (or the environment).");
  }
  return { kind, name: said("DATA_SET_NAME", file, env) || "Unknown" };
}
