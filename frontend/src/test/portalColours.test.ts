/** The portal and the sign-in card can be read in both themes. The portal had the dark theme's light
 *  text on a page the app shell painted near-white in every theme; the sign-in heading was white on
 *  the card, which is white in every theme. */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const src = (path: string) => readFileSync(resolve(__dirname, '..', path), 'utf8');
const index = src('index.css');
const theme = src('theme.css');

/** The declarations of the first rule with exactly this selector. */
const rule = (css: string, selector: string): Record<string, string> => {
  const at = css.indexOf(`\n${selector} {`);
  if (at < 0) return {};
  const body = css.slice(css.indexOf('{', at) + 1, css.indexOf('}', at)).replace(/\/\*[\s\S]*?\*\//g, '');
  return Object.fromEntries(body.split(';').filter((d) => d.includes(':')).map((d) => {
    const i = d.indexOf(':');
    return [d.slice(0, i).trim(), d.slice(i + 1).trim()];
  }));
};
const light = rule(theme, ':root');
const themes: Record<string, Record<string, string>> = { light, dark: { ...light, ...rule(theme, ':root.dark') } };

const luminance = (hex: string) => {
  const full = hex.length === 4 ? hex.replace(/[0-9a-f]/gi, '$&$&') : hex;
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(full.slice(i, i + 2), 16) / 255)
    .map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};
const contrast = (a: string, b: string) => {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
};
/** A colour declaration's value in a theme: `var(--wc-text, #111)` is the theme's --db-text. */
const colour = (value: string, own: Record<string, string>, scope: Record<string, string> = {}): string => {
  const name = /^var\((--[\w-]+)/.exec(value)?.[1];
  if (!name) return value;
  const found = scope[name] ?? own[name.replace('--wc-', '--db-')];
  if (!found) throw new Error(`${name} is set by no theme`);
  return found;
};

const shell = /data-wc="app" className="([^"]*)"/.exec(src('App.tsx'))?.[1] ?? '';

describe.each(['light', 'dark'])('%s theme', (name) => {
  const own = themes[name];

  it('the page behind the portal is the theme\'s, and its text can be read on it', () => {
    expect(shell).toContain('wc-app');
    expect(shell).not.toMatch(/\b(bg|text)-slate/);
    const page = colour(rule(index, '.wc-app').background, own);
    for (const selector of ['.wc-app', '.wc-portal-header h2', '.wc-portal-company', '.wc-portal-section-title',
      '.wc-portal-table th', '.wc-portal-table td', '.wc-portal-empty', '.wc-portal-loading', '.wc-console-tabs button',
      '.wc-console-tabs button.is-active', '.wc-console-hint', '.wc-console-link']) {
      expect(contrast(colour(rule(index, selector).color, own), page), selector).toBeGreaterThanOrEqual(4.5);
    }
  });

  it('a button\'s words can be read on it', () => {
    for (const selector of ['.wc-portal-dashboard button:not(.wc-portal-card):not(.wc-console-link):not(.wc-console-tabs button)',
      '.wc-console-dialog button:not(.wc-console-link)']) {
      const button = rule(index, selector);
      expect(contrast(colour(button.color, own), colour(button.background, own)), selector).toBeGreaterThanOrEqual(4.5);
    }
  });

  it('the sign-in card names its own colours, as the other password pages do', () => {
    const form = src('components/auth/SignInForm.tsx');
    expect(form).toContain('wc-auth-form');
    const markup = form.replace(/\{\/\*[\s\S]*?\*\/\}/g, '');
    expect(markup.match(/dark:text-[\w/-]+/g)).toBeNull();
    const card = rule(index, '.wc-auth-form');
    for (const selector of ['.wc-portal-section-title', '.wc-console-hint', '.wc-auth-form a', '.wc-auth-form label']) {
      expect(contrast(colour(rule(index, selector).color, own, card), '#ffffff'), selector).toBeGreaterThanOrEqual(4.5);
    }
    const submit = rule(index, '.wc-auth-form button[type="submit"]');
    expect(contrast(colour(submit.color, own, card), colour(submit.background, own, card))).toBeGreaterThanOrEqual(4.5);
  });
});
