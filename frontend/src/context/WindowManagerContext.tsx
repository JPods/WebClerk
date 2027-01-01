/* LastChecked: 2026-03-14 | WhereUsed: TODO(wc3-schema-audit) | WhoCreated: Unknown */
import React, { createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPath, useLocation, useNavigate } from "react-router-dom";
import { windowHolding } from "@/routes/openPages";

export type WindowEntry = {
  path: string;
  title: string;
  minimized: boolean;
  maximized: boolean;
  x: number;
  y: number;
  width: number;
  height: number;
  openedAt: number;
};

export type EnsureWindowOptions = {
  maximized?: boolean;
  width?: number;
  height?: number;
  x?: number;
  y?: number;
};

type WindowManagerCtx = {
  windows: WindowEntry[];
  activePath: string | null;
  ensureWindow: (path: string, title?: string, options?: EnsureWindowOptions) => void;
  closeWindow: (path: string) => void;
  /** Every window goes, and nothing is set aside for an Undo: the person has left. */
  closeAll: () => void;
  minimizeWindow: (path: string, minimized?: boolean) => void;
  activateWindow: (path: string) => void;
  /** A page in the window asks to be told before it closes, however it is closed: it sets unsaved edits aside then.
   *  Returns the way to stop. */
  beforeClose: (path: string, tell: () => void) => () => void;
  updateWindowPosition: (path: string, x: number, y: number) => void;
  maximizeWindow: (path: string, maximized?: boolean) => void;
  updateWindowSize: (path: string, width: number, height: number) => void;
  updateWindowPath: (oldPath: string, newPath: string, newTitle?: string) => void;
  setNavigate: (nav: (path: string) => void) => void;
  /** Base pathname that ensureWindow just navigated to — AppLayout checks this to avoid creating a duplicate auto-window. */
  skipAutoCreateForPathRef: React.MutableRefObject<string | null>;
};

const WindowManagerContext = createContext<WindowManagerCtx | null>(null);

/** The window in front: the last of the list that is not minimized; null when there is none. */
const inFrontOf = (windows: WindowEntry[]) => windows.filter((w) => !w.minimized).slice(-1)[0]?.path ?? null;
/** The list with `window` last, so in front. */
const raised = (windows: WindowEntry[], window: WindowEntry) => [...windows.filter((w) => w.path !== window.path), window];

export const WindowManagerProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  // Back to front. The active window is read from it and never kept beside it: kept apart, it could name a window
  // already closed, and the page then in front was dead (inert) until another was clicked (live test 2027-01-01).
  const [windows, setWindows] = useState<WindowEntry[]>([]);
  const activePath = inFrontOf(windows);
  const openedCounter = useRef(0);
  const navigateRef = useRef<((path: string) => void) | null>(null);
  const skipAutoCreateForPathRef = useRef<string | null>(null);
  
  const setNavigate = useCallback((nav: (path: string) => void) => {
    navigateRef.current = nav;
  }, []);

  const ensureWindow = useCallback((path: string, title = path, options?: EnsureWindowOptions) => {
    // Record the base pathname so AppLayout's useEffect skips duplicate auto-creation
    skipAutoCreateForPathRef.current = path.split('?')[0];
    if (navigateRef.current) {
      navigateRef.current(path);
    }
    const openedAt = openedCounter.current++;
    setWindows((prev) => {
      const existing = windowHolding(prev, path);
      if (existing) {
        if (existing.path === path && !existing.minimized && existing.title === title) return inFrontOf(prev) === path ? prev : raised(prev, existing);
        return raised(prev.filter((w) => w !== existing), {
          ...existing,
          path,
          minimized: false,
          title,
          maximized: options?.maximized ?? existing.maximized,
          width: options?.width ?? existing.width,
          height: options?.height ?? existing.height,
          x: options?.x ?? existing.x,
          y: options?.y ?? existing.y,
        });
      }
      const stagger = 28 * prev.length;
      return [
        ...prev,
        {
          path,
          title,
          minimized: false,
          maximized: options?.maximized ?? true,
          x: options?.x ?? stagger,
          y: options?.y ?? stagger,
          width: options?.width ?? 980,
          height: options?.height ?? 640,
          openedAt,
        },
      ];
    });
  }, []);

  const closing = useRef(new Map<string, Set<() => void>>());
  const beforeClose = useCallback((path: string, tell: () => void) => {
    const told = closing.current.get(path) ?? new Set();
    closing.current.set(path, told.add(tell));
    return () => { told.delete(tell); };
  }, []);

  // Closing the window in front returns the address to the window now in front, so a reload
  // or anything reading the address sees that window, not the closed one (Bill, 2026-10-31).
  const closeWindow = useCallback((path: string) => {
    closing.current.get(path)?.forEach((tell) => tell());
    const fallback = inFrontOf(windows.filter((w) => w.path !== path));
    setWindows((prev) => prev.filter((w) => w.path !== path));
    if (fallback && path === activePath && navigateRef.current) {
      skipAutoCreateForPathRef.current = fallback.split('?')[0];
      navigateRef.current(fallback);
    }
  }, [windows, activePath]);

  const closeAll = useCallback(() => {
    skipAutoCreateForPathRef.current = null;
    setWindows([]);
  }, []);

  const minimizeWindow = useCallback((path: string, minimized = true) => {
    setWindows((prev) => prev.map((w) => (w.path === path ? { ...w, minimized, maximized: minimized ? false : w.maximized } : w)));
  }, []);

  const activateWindow = useCallback((path: string) => {
    // Only navigate when switching TO a different window — not when clicking
    // inside the already-active window.  Re-navigating the active window's
    // original path can strip query params (?model=X) or revert a pathname
    // that the DataBrowser changed via handleSelectModel, causing the model
    // to snap back to the window's creation-time path.
    if (navigateRef.current && path !== activePath) {
      navigateRef.current(path);
    }
    setWindows((prev) => {
      const target = prev.find((w) => w.path === path);
      if (!target || inFrontOf(prev) === path) return prev;
      return raised(prev, { ...target, minimized: false });
    });
  }, [activePath]);

  const updateWindowPosition = useCallback((path: string, x: number, y: number) => {
    setWindows((prev) => prev.map((w) => (w.path === path ? { ...w, x, y } : w)));
  }, []);

  const maximizeWindow = useCallback((path: string, maximized = true) => {
    setWindows((prev) => prev.map((w) => (w.path === path ? { ...w, maximized, minimized: false } : w)));
  }, []);

  const updateWindowSize = useCallback((path: string, width: number, height: number) => {
    setWindows((prev) => prev.map((w) => (w.path === path ? { ...w, width, height } : w)));
  }, []);

  const updateWindowPath = useCallback((oldPath: string, newPath: string, newTitle?: string) => {
    setWindows((prev) => prev.map((w) =>
      w.path === oldPath ? { ...w, path: newPath, title: newTitle ?? newPath } : w
    ));
  }, []);

  const api = useMemo<WindowManagerCtx>(
    () => ({ windows, activePath, ensureWindow, closeWindow, closeAll, minimizeWindow, activateWindow, beforeClose, updateWindowPosition, maximizeWindow, updateWindowSize, updateWindowPath, setNavigate, skipAutoCreateForPathRef }),
    [windows, activePath, ensureWindow, closeWindow, closeAll, minimizeWindow, activateWindow, beforeClose, updateWindowPosition, maximizeWindow, updateWindowSize, updateWindowPath, setNavigate]
  );

  return <WindowManagerContext.Provider value={api}>{children}</WindowManagerContext.Provider>;
};

// Hook component to connect React Router's navigate to WindowManager
export const WindowManagerNavigationSync: React.FC = () => {
  const navigate = useNavigate();
  const { setNavigate } = useWindowManager();
  // Where the browser is. Going there again wrote a second history entry: a side-menu click took two presses of Back,
  // and Back itself wrote one and lost Forward (click test 2027-01-01).
  const here = createPath(useLocation());
  const at = useRef(here);
  useLayoutEffect(() => { at.current = here; }, [here]);

  useEffect(() => {
    setNavigate((path) => {
      if (path === at.current) return;
      at.current = path;                            // a second call in the same click comes before the page is drawn again
      navigate(path);
    });
  }, [navigate, setNavigate]);
  
  return null;
};

export const useWindowManager = () => {
  const ctx = useContext(WindowManagerContext);
  if (!ctx) throw new Error("useWindowManager must be used within WindowManagerProvider");
  return ctx;
};

/** Safe version that returns null instead of throwing when outside the provider. */
export const useWindowManagerSafe = () => useContext(WindowManagerContext);