import { expect, it } from 'vitest';
import { svgDrawing } from './svgDrawing';

const draw = (inside: string) => svgDrawing(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9">${inside}</svg>`)!;

it('keeps the shapes, their look and the part numbers the viewer reads', () => {
  const g = draw('<g id="a" data-part="P1"><path d="M0 0" style="fill:red"/><use href="#a"/><text>Bolt</text></g>').firstElementChild!;
  expect(g.getAttribute('data-part')).toBe('P1');
  expect(g.querySelector('path')!.getAttribute('style')).toBe('fill:red');
  expect(g.querySelector('use')!.getAttribute('href')).toBe('#a');
  expect(g.textContent).toBe('Bolt');
});
it('leaves out what is not on the list: elements, handlers and addresses outside the drawing', () => {
  const svg = draw('<script>marker</script><foreignObject><p>marker</p></foreignObject><animate/><style>marker</style>'
    + '<image href="https://example.com/x.png"/><rect onclick="marker" fill="url(https://example.com/x)" width="1"/><use href="https://example.com/#x"/>');
  expect(Array.from(svg.children).map(c => c.localName)).toEqual(['rect', 'use']);
  expect(svg.querySelector('rect')!.getAttributeNames()).toEqual(['width']);
  expect(svg.querySelector('use')!.getAttributeNames()).toEqual([]);
  expect(svg.textContent).not.toContain('marker');
});
it('is null for what is not an SVG', () => { expect(svgDrawing('<p>marker</p>')).toBeNull(); });
