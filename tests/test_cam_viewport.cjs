const assert = require('node:assert/strict');

(async () => {
  const {camViewport} = await import('../ui/src/cam-viewport.js');
  const bounds = [0, 0, 24, 14];
  const bitmap = {width: 720, height: 360};
  // A mounted PCB preview has no layout size after switching away from Project.
  assert.equal(camViewport({...bitmap, clientWidth: 0, clientHeight: 0}, bounds, true), null);
  assert.equal(camViewport({...bitmap, clientWidth: 60, clientHeight: 30}, bounds, true), null);
  const visible = camViewport({...bitmap, clientWidth: 480, clientHeight: 240}, bounds, true);
  assert.deepEqual(visible, {pixel: 1.5, scale: 270 / 14});
  assert.ok(visible.scale / 2 > 0, 'a 1 mm drill has a positive radius once visible');
  console.log('CAM viewport: hidden and narrow canvases are skipped, reopening restores a positive scale.');
})().catch(error => { console.error(error); process.exitCode = 1; });
