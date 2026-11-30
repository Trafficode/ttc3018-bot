const assert = require('node:assert/strict');

(async () => {
  const {formatMillingTime, millingSeconds} = await import('../ui/src/milling-time.js');
  const motion = {fixedSeconds: 9.2, xyTravelMm: 5, fixedRapidZMm: .15,
    entries: 2, entrySecondsPerMm: 3, firstXY: [0, 0]};
  const limits = {travel_clearance_mm: 3, xy_feed_mm_min: 60};
  assert.equal(millingSeconds(null, limits), null);
  assert.ok(Math.abs(millingSeconds(motion, limits, ['$112=120']) - 26.275) < 1e-9);
  assert.ok(Math.abs(millingSeconds(motion, limits, ['$112=120'], {approach:.5}) - 21.275) < 1e-9);
  assert.ok(Math.abs(millingSeconds(motion, limits, ['$112=120'], {startXY:[3, 4]}) - 31.275) < 1e-9);
  assert.ok(millingSeconds(motion, {...limits, xy_feed_mm_min: 120}) < millingSeconds(motion, limits));
  assert.equal(formatMillingTime(3671.1), '1 godz. 1 min 11 s');
  assert.equal(formatMillingTime(59.6), '1 min');
  assert.equal(formatMillingTime(null), null);
})().catch(error => { console.error(error); process.exitCode = 1; });
