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
it('keeps a style that calls only colours and transforms, and leaves out one that could fetch', () => {
  const svg = draw('<g data-part="Bolt (M8)"/><rect fill="url(#a)" style="fill:rgb(1,2,3)" transform="rotate(5) translate(1 2)"/>'
    + ['image-set(\'https://example.com/x\' 1x)', '-webkit-image-set(url(#a) 1x)', 'src(\'https://example.com/x\')', 'cross-fade(red, red)']
      .map((v) => `<path style="fill:${v}" fill="${v}"/>`).join(''));
  expect(svg.querySelector('g')!.getAttribute('data-part')).toBe('Bolt (M8)');
  expect(svg.querySelector('rect')!.getAttributeNames()).toEqual(['fill', 'style', 'transform']);
  expect(Array.from(svg.querySelectorAll('path')).flatMap((p) => p.getAttributeNames())).toEqual([]);
});
it('is null for what is not an SVG', () => { expect(svgDrawing('<p>marker</p>')).toBeNull(); });
