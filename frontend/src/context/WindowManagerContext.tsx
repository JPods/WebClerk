/* LastChecked: 2026-03-14 | WhereUsed: TODO(wc3-schema-audit) | WhoCreated: Unknown */
import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";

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

export const WindowManagerProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [windows, setWindows] = useState<WindowEntry[]>([]);
  const [activePath, setActivePath] = useState<string | null>(null);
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
    setWindows((prev) => {
      const existing = prev.find((w) => w.path === path);
      if (existing) {
        const needsUpdate = existing.minimized || existing.title !== title;
        if (!needsUpdate) {
          setActivePath(path);
          return prev;
        }
        const updated = prev.map((w) =>
          w.path === path
            ? {
                ...w,
                minimized: false,
                title,
                maximized: options?.maximized ?? w.maximized,
                width: options?.width ?? w.width,
                height: options?.height ?? w.height,
                x: options?.x ?? w.x,
                y: options?.y ?? w.y,
              }
            : w
        );
        setActivePath(path);
        return updated;
      }
      const stagger = 28 * prev.length;
      const maximized = options?.maximized ?? true;
      setActivePath(path);
      return [
        ...prev,
        {
          path,
          title,
          minimized: false,
          maximized,
          x: options?.x ?? stagger,
          y: options?.y ?? stagger,
          width: options?.width ?? 980,
          height: options?.height ?? 640,
          openedAt: openedCounter.current++,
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
    const next = windows.filter((w) => w.path !== path);
    const fallback = next.length ? next[next.length - 1].path : null;
    setWindows(next);
    setActivePath(fallback);
    if (fallback && path === activePath && navigateRef.current) {
      skipAutoCreateForPathRef.current = fallback.split('?')[0];
      navigateRef.current(fallback);
    }
  }, [windows, activePath]);

  const minimizeWindow = useCallback(
    (path: string, minimized = true) => {
      setWindows((prev) => {
        const updated = prev.map((w) => (w.path === path ? { ...w, minimized, maximized: minimized ? false : w.maximized } : w));
        if (minimized && activePath === path) {
          const fallback = updated.filter((w) => !w.minimized).slice(-1)[0]?.path || null;
          setActivePath(fallback);
        }
        return updated;
      });
    },
    [activePath]
  );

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
      if (!target) return prev;
      const rest = prev.filter((w) => w.path !== path);
      setActivePath(path);
      return [...rest, { ...target, minimized: false }];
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
    setActivePath((prev) => prev === oldPath ? newPath : prev);
  }, []);

  const api = useMemo<WindowManagerCtx>(
    () => ({ windows, activePath, ensureWindow, closeWindow, minimizeWindow, activateWindow, beforeClose, updateWindowPosition, maximizeWindow, updateWindowSize, updateWindowPath, setNavigate, skipAutoCreateForPathRef }),
    [windows, activePath, ensureWindow, closeWindow, minimizeWindow, activateWindow, beforeClose, updateWindowPosition, maximizeWindow, updateWindowSize, updateWindowPath, setNavigate]
  );

  return <WindowManagerContext.Provider value={api}>{children}</WindowManagerContext.Provider>;
};

// Hook component to connect React Router's navigate to WindowManager
export const WindowManagerNavigationSync: React.FC = () => {
  const navigate = useNavigate();
  const { setNavigate } = useWindowManager();
  
  useEffect(() => {
    setNavigate(navigate);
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