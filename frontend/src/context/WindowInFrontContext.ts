/** Whether the window a component is drawn in is the one in front (routes/PrivateRoute gives each window its
 *  MacWindowChrome, which says so). A record's form reads it to give its edit hold back when the person goes to
 *  another page: the window stays open behind, and held, it kept everyone else out of the record until the hold ran
 *  out (browser pass 2026-12-30, defect 16). Outside any window (a test, a framed page) a component is in front. */
import { createContext, useContext } from 'react';

export const WindowInFront = createContext(true);
export const useWindowInFront = (): boolean => useContext(WindowInFront);
