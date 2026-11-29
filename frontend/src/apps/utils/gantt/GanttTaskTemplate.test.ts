/**
 * A gantt label that runs past the end of its bar is read on the chart, not on the bar: the part
 * past the bar takes the theme's text colour in light and dark (lead's browser look, 2026-11-28:
 * white on white past a red bar in light, navy on near-black past a blue bar in dark).
 */
import { describe, expect, it } from 'vitest';
import { labelOnBar, labelStyle } from './GanttTaskTemplate';

describe('gantt label on and past its bar', () => {
  it('measures the part of the label that lies on the bar', () => {
    expect(labelOnBar(300, 120)).toBe(180);
    expect(labelOnBar(300.4, 120.1)).toBe(180);
    expect(labelOnBar(100, 140)).toBe(0);            // the label starts past the bar: all of it is on the chart
  });

  it('takes the bar colour up to the bar end and the theme text colour after it', () => {
    const style = labelStyle(180);
    expect(style.backgroundImage).toBe('linear-gradient(to right, currentColor 180px, var(--db-text) 180px)');
    expect(style.color).toBe('inherit');              // currentColor is the bar's contrast colour
    expect(style.WebkitTextFillColor).toBe('transparent');
    expect(style.backgroundClip).toBe('text');
  });

  it('is all bar colour until the bar is measured', () => {
    expect(labelStyle(null).backgroundImage).toBe('linear-gradient(to right, currentColor 100%, var(--db-text) 100%)');
  });
});
