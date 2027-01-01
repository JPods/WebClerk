/** A stored address as a link this app may open, or undefined: a web page (http, https), a mail, phone
 *  or text address, or a path on this site. Any other scheme (one that runs, a file, data) is not a
 *  link. Every href or window.open built from record text goes through here (D3-01, 2026-12-25). */
export function safeHref(stored: unknown): string | undefined {
  const address = typeof stored === 'string' ? stored.trim() : '';
  if (!address) return undefined;
  try {
    const { protocol } = new URL(address, window.location.origin);      // read as the browser will read it
    return ['http:', 'https:', 'mailto:', 'tel:', 'sms:'].includes(protocol) ? address : undefined;
  } catch {
    return undefined;
  }
}

/** A mail link with its subject and body. A mailto address writes a space as %20: the + that URLSearchParams
 *  writes is a plus sign to a mail program. */
export function mailtoLink(email: string, parts: { subject?: string; body?: string }): string {
  const query = Object.entries(parts).filter(([, text]) => text).map(([name, text]) => `${name}=${encodeURIComponent(text!)}`);
  return `mailto:${email}${query.length ? `?${query.join('&')}` : ''}`;
}
