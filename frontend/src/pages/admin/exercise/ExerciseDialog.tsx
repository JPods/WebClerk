/**
 * ExerciseDialog — the dialog of an exercise, beside the field it is about (or at the top right
 * when it is about the whole form). It stays until the person answers it.
 */
import React, { useLayoutEffect, useRef } from 'react';
import { createPortal } from 'react-dom';

const GAP = 12;

/** Beside the target: under it, else over it, else right, else left, so the fields on its own row
 *  stay in sight; always on the screen. */
export function placeBeside(target: { left: number; right: number; top: number; bottom: number },
                            size: { width: number; height: number }, view: { width: number; height: number }) {
  const left = Math.min(Math.max(GAP, target.left), Math.max(GAP, view.width - size.width - GAP));
  if (target.bottom + GAP + size.height <= view.height - GAP) return { left, top: target.bottom + GAP };
  if (target.top - GAP - size.height >= GAP) return { left, top: target.top - GAP - size.height };
  const top = Math.min(Math.max(GAP, target.top), Math.max(GAP, view.height - size.height - GAP));
  if (target.right + GAP + size.width <= view.width - GAP) return { left: target.right + GAP, top };
  return { left: Math.max(GAP, target.left - GAP - size.width), top };
}

const ExerciseDialog: React.FC<{
  title: string; count: string; target: HTMLElement | null; children: React.ReactNode; buttons: React.ReactNode;
}> = ({ title, count, target, children, buttons }) => {
  const ref = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const box = ref.current;
    if (!box) return;
    const place = () => {
      const size = { width: box.offsetWidth, height: box.offsetHeight };
      const at = target?.isConnected ? placeBeside(target.getBoundingClientRect(), size, { width: window.innerWidth, height: window.innerHeight })
        : { left: Math.max(GAP, window.innerWidth - size.width - 2 * GAP), top: 96 };
      box.style.left = `${at.left}px`;
      box.style.top = `${at.top}px`;
    };
    target?.setAttribute('data-fs-point', '');
    target?.scrollIntoView({ block: 'center' });
    place();
    const watch = new ResizeObserver(place);
    watch.observe(box);
    if (target) watch.observe(target);
    window.addEventListener('resize', place);
    window.addEventListener('scroll', place, true);
    return () => {
      target?.removeAttribute('data-fs-point');
      watch.disconnect();
      window.removeEventListener('resize', place);
      window.removeEventListener('scroll', place, true);
    };
  }, [target]);
  // On the body: inside the app shell 'fixed' is measured from the shell, not from the window.
  return createPortal(
    <div ref={ref} className="fs-float fs-exercise-dialog" data-theme="dark" role="dialog" aria-label={title} data-wc="exercise-dialog">
      <div className="fs-exercise-head"><strong>{title}</strong><span className="fs-steps-model">{count}</span></div>
      <div className="fs-float-body">{children}</div>
      <div className="fs-exercise-buttons">{buttons}</div>
    </div>,
    document.body,
  );
};

export default ExerciseDialog;
