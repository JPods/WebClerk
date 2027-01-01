import { formatDt } from '@/utils/fieldFormatters';

/**
 * ConsoleCapture — intercepts console output and stores in a ring buffer.
 *
 * Alice can read captured logs via the Alice Dashboard or "Send to Alice" button.
 * Captures console.log, console.warn, console.error.
 * Stores last 200 entries with timestamps.
 *
 * Usage:
 *   import { consoleCapture } from '@/utils/consoleCapture';
 *   consoleCapture.start();  // begin capturing (call once at app init)
 *   consoleCapture.stop();   // stop capturing
 *   consoleCapture.getEntries();  // get captured entries
 *   consoleCapture.sendToAlice(); // POST to wcapi as an alice_observation
 *   consoleCapture.clear();  // clear buffer
 */

const MAX_ENTRIES = 200;

export interface ConsoleEntry {
  dt: number;       // epoch ms
  level: 'log' | 'warn' | 'error';
  args: string[];   // stringified arguments
}

let entries: ConsoleEntry[] = [];
let capturing = false;
// Alice's log (alice_observation) is written by an admin or a superuser; the employee roles have
// no access to it, so their errors stay here for Get Help instead of a 403 every minute (time
// acceptance F2). A refusal anyway stops the sending until the page is loaded again.
let refused = false;
function mayReport(): boolean {
  if (refused || typeof localStorage === 'undefined') return false;
  try {
    const login = JSON.parse(localStorage.getItem('userProfile') || 'null');
    return !!login && (login.is_superuser === true || login.role === 'admin');
  } catch {
    return false;
  }
}
let origLog: typeof console.log;
let origWarn: typeof console.warn;
let origError: typeof console.error;

function stringify(args: any[]): string[] {
  return args.map((a) => {
    if (typeof a === 'string') return a;
    try { return JSON.stringify(a); }
    catch { return String(a); }
  });
}

function capture(level: 'log' | 'warn' | 'error', args: any[]) {
  entries.push({
    dt: Date.now(),
    level,
    args: stringify(args),
  });
  if (entries.length > MAX_ENTRIES) entries = entries.slice(-MAX_ENTRIES);
}

function start() {
  if (capturing) return;
  origLog = console.log;
  origWarn = console.warn;
  origError = console.error;

  console.log = (...args: any[]) => { capture('log', args); origLog.apply(console, args); };
  console.warn = (...args: any[]) => { capture('warn', args); origWarn.apply(console, args); };
  console.error = (...args: any[]) => { capture('error', args); origError.apply(console, args); };
  capturing = true;
}

function stop() {
  if (!capturing) return;
  console.log = origLog;
  console.warn = origWarn;
  console.error = origError;
  capturing = false;
}

function getEntries(): ConsoleEntry[] {
  return [...entries];
}

function getErrors(): ConsoleEntry[] {
  return entries.filter((e) => e.level === 'error' || e.level === 'warn');
}

function clear() {
  entries = [];
}

function getSummary(): { total: number; errors: number; warns: number; last5: ConsoleEntry[] } {
  return {
    total: entries.length,
    errors: entries.filter((e) => e.level === 'error').length,
    warns: entries.filter((e) => e.level === 'warn').length,
    last5: entries.slice(-5),
  };
}

/** Whether the log reached Alice. */
async function sendToAlice(context?: string): Promise<boolean> {
  const errors = getErrors();
  if (!mayReport() || (!errors.length && !context)) return false;

  const body = [
    context ? `Context: ${context}` : '',
    `Console: ${entries.length} total, ${errors.length} errors/warnings`,
    '',
    ...errors.slice(-20).map((e) =>
      `[${formatDt(e.dt, 'datetime')}] ${e.level.toUpperCase()}: ${e.args.join(' ').slice(0, 200)}`
    ),
  ].join('\n').slice(0, 250); // wcapi name field limit

  try {
    const { createRecord } = await import('@/api/wcapi');
    await createRecord('alice_observation', {
      source: 'console-capture',
      category: 'console',
      message: body,
      detail: JSON.stringify({
        entries: errors.slice(-20),
        all_count: entries.length,
        error_count: errors.length,
        context,
        dt_captured: Date.now(),
        url: window.location.href,
        user_agent: navigator.userAgent,
      }),
    });
    // Clear sent errors so we don't re-send
    entries = entries.filter((e) => e.level === 'log');
    return true;
  } catch (err: any) {
    if (err?.response?.status === 403) refused = true;
    // Swallow. Do NOT log via console.error — that gets captured,
    // added to the error buffer, and triggers the next flush to send
    // it again. That's the loop.
    return false;
  }
}

// Auto-flush: send errors/warnings to Alice every 60s if any exist
let flushInterval: ReturnType<typeof setInterval> | null = null;

function startAutoFlush(intervalMs = 60_000) {
  if (flushInterval) return;
  flushInterval = setInterval(() => {
    const errors = getErrors();
    if (errors.length > 0) {
      sendToAlice('auto-flush');
    }
  }, intervalMs);
}

function stopAutoFlush() {
  if (flushInterval) { clearInterval(flushInterval); flushInterval = null; }
}

// On-demand: get a formatted report for Claude/Allie vectorstores
function getReport(): string {
  const lines = entries.slice(-50).map((e) =>
    `[${new Date(e.dt).toISOString()}] ${e.level.toUpperCase()}: ${e.args.join(' ').slice(0, 300)}`
  );
  return lines.join('\n');
}

export const consoleCapture = {
  start, stop, getEntries, getErrors, clear, getSummary,
  mayReport, sendToAlice, startAutoFlush, stopAutoFlush, getReport,
};
