const assert = require('node:assert/strict');

(async () => {
  const {fineDepthPresets, pcbPresets} = await import('../ui/src/pcb-fields.js');
  const depths = Array.from({length:20}, (_,i) => Number((.01*(i+1)).toFixed(2)));
  assert.deepEqual(fineDepthPresets, depths);
  assert.deepEqual(pcbPresets.stepDownMm, [...depths.slice(1), .25, .3, .4, .5]);
  console.log('Depth presets: hundredths and minimum outline step PASS');
})().catch(error => {console.error(error);process.exitCode=1;});
