export function camViewport(canvas, bounds, showProbePoints) {
  const {width, height, clientWidth, clientHeight} = canvas;
  // The project stays mounted behind other tabs. ResizeObserver redraws the
  // preview when it becomes visible and has a measurable size again.
  if (!clientWidth || !clientHeight) return null;
  const pixel = width / clientWidth;
  const padding = showProbePoints ? Math.max(18, 30 * pixel) : 18;
  const [x0, y0, x1, y1] = bounds;
  const scale = Math.min((width - padding * 2) / (x1 - x0), (height - padding * 2) / (y1 - y0));
  return Number.isFinite(scale) && scale > 0 ? {pixel, scale} : null;
}
