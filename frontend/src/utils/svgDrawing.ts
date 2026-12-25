/**
 * An SVG file's text as a drawing that can be put in the page, or null when it is not an SVG.
 * An allow-list: the shapes, text and attributes named here are copied into a new element, and
 * everything else is left out. A link inside the drawing may point only inside it (#id). A drawing's
 * own <style> is left out too: it would restyle the whole app (D3-19, 2026-12-25).
 */
const SVG = 'http://www.w3.org/2000/svg';
const TAGS = new Set(['svg', 'g', 'defs', 'symbol', 'use', 'title', 'desc', 'path', 'rect', 'circle', 'ellipse',
  'line', 'polyline', 'polygon', 'text', 'tspan', 'linearGradient', 'radialGradient', 'stop', 'clipPath', 'mask',
  'pattern', 'marker']);
const ATTRIBUTES = new Set(['id', 'class', 'viewBox', 'width', 'height', 'preserveAspectRatio', 'version', 'transform',
  'd', 'x', 'y', 'x1', 'y1', 'x2', 'y2', 'cx', 'cy', 'r', 'rx', 'ry', 'fx', 'fy', 'dx', 'dy', 'points', 'rotate',
  'pathLength', 'textLength', 'lengthAdjust', 'offset', 'gradientUnits', 'gradientTransform', 'spreadMethod',
  'clipPathUnits', 'maskUnits', 'maskContentUnits', 'patternUnits', 'patternContentUnits', 'patternTransform',
  'markerWidth', 'markerHeight', 'markerUnits', 'refX', 'refY', 'orient', 'fill', 'fill-opacity', 'fill-rule',
  'stroke', 'stroke-width', 'stroke-opacity', 'stroke-linecap', 'stroke-linejoin', 'stroke-miterlimit',
  'stroke-dasharray', 'stroke-dashoffset', 'opacity', 'color', 'display', 'visibility', 'clip-path', 'clip-rule',
  'mask', 'marker-start', 'marker-mid', 'marker-end', 'stop-color', 'stop-opacity', 'vector-effect', 'style',
  'font-family', 'font-size', 'font-style', 'font-weight', 'letter-spacing', 'text-anchor', 'dominant-baseline',
  'alignment-baseline', 'role', 'aria-label', 'aria-hidden']);
/** Names a person reads or the viewer looks up: text, never read as a style. */
const isName = (name: string) => name.startsWith('data-') || name.startsWith('aria-') || ['id', 'class', 'role'].includes(name);
/** The functions a style or a transform may call. Anything else could fetch (image-set, src). */
const FUNCTIONS = new Set(['rgb', 'rgba', 'hsl', 'hsla', 'matrix', 'translate', 'translatex', 'translatey', 'scale',
  'scalex', 'scaley', 'rotate', 'skewx', 'skewy', 'calc', 'url']);
/** A url() may name a part of this drawing, and nothing outside it. */
const reachesOut = (value: string) => value.includes('\\') || /url\(\s*(?!["']?#)/i.test(value)
  || Array.from(value.matchAll(/([\w-]+)\s*\(/g)).some(([, called]) => !FUNCTIONS.has(called.toLowerCase()));

function copy(from: Element): Element | null {
  if (from.namespaceURI !== SVG || !TAGS.has(from.localName)) return null;
  const to = document.createElementNS(SVG, from.localName);
  for (const { localName, name, value } of Array.from(from.attributes)) {
    if (localName === 'href') { if (value.startsWith('#')) to.setAttribute('href', value); }
    else if ((ATTRIBUTES.has(name) || name.startsWith('data-')) && (isName(name) || !reachesOut(value))) to.setAttribute(name, value);
  }
  for (const child of Array.from(from.childNodes)) {
    if (child.nodeType === Node.TEXT_NODE) to.append(child.textContent ?? '');
    else if (child.nodeType === Node.ELEMENT_NODE) { const kept = copy(child as Element); if (kept) to.append(kept); }
  }
  return to;
}

export function svgDrawing(raw: string): Element | null {
  const root = new DOMParser().parseFromString(raw, 'image/svg+xml').documentElement;
  return root.localName === 'svg' ? copy(root) : null;
}
