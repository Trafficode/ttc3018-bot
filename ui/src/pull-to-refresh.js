const pullThreshold = 76;
const hintThreshold = 16;
const gestureThreshold = 6;
const interactive = 'button, a, input, select, textarea, label, summary, [contenteditable], [role="option"], [role="tab"]';

export function attachPullToRefresh(root, showHint, refresh) {
  let start = null;
  let hint = '';
  let attached = true;
  function show(next) {
    if (hint !== next) {
      hint = next;
      showHint(next);
    }
  }
  function reset() {
    start = null;
    show('');
  }
  function down(event) {
    if (hint === 'refreshing') return;
    reset();
    if (event.touches.length !== 1 || root.querySelector('dialog[open]') || event.target.closest(interactive)
        || event.target.closest('.mobile-page-window')?.scrollTop > 0) return;
    const touch = event.touches[0];
    start = {id:touch.identifier, x:touch.clientX, y:touch.clientY, claimed:false};
  }
  function distance(touch) {
    const horizontal = Math.abs(touch.clientX - start.x);
    const vertical = touch.clientY - start.y;
    if (vertical <= -gestureThreshold || horizontal > Math.max(gestureThreshold, vertical * .65)) {
      reset();
      return 0;
    }
    return vertical;
  }
  function move(event) {
    if (!start) return;
    const touch = event.touches[0];
    if (event.touches.length !== 1 || touch.identifier !== start.id || root.querySelector('dialog[open]')) {
      reset();
      return;
    }
    const vertical = distance(touch);
    if (!start) return;
    if (vertical >= gestureThreshold && event.cancelable) {
      event.preventDefault();
      start.claimed = true;
    }
    if (!start.claimed) return;
    show(vertical >= pullThreshold ? 'ready' : vertical >= hintThreshold ? 'pulling' : '');
  }
  async function up(event) {
    if (!start) return;
    const touch = event.changedTouches[0];
    if (!start.claimed || touch?.identifier !== start.id || root.querySelector('dialog[open]')
        || distance(touch) < pullThreshold) {
      reset();
      return;
    }
    start = null;
    if (event.cancelable) event.preventDefault();
    show('refreshing');
    try {
      await refresh();
    } finally {
      if (attached) show('');
    }
  }
  function cancel() {
    if (start) reset();
  }
  const listeners = {touchstart:down, touchmove:move, touchend:up, touchcancel:cancel};
  for (const [type, handler] of Object.entries(listeners)) {
    root.addEventListener(type, handler, {passive:type === 'touchstart' || type === 'touchcancel'});
  }
  return () => {
    attached = false;
    for (const [type, handler] of Object.entries(listeners)) root.removeEventListener(type, handler);
  };
}
