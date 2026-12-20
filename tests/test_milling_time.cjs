const assert = require('node:assert/strict');

(async () => {
  const {formatMillingTime, millingSeconds, projectTime, stageEstimate} = await import('../ui/src/milling-time.js');
  const motion = {fixedSeconds: 9.2, xyTravelMm: 5, fixedRapidZMm: .15,
    entries: 2, entrySecondsPerMm: 3, firstXY: [0, 0]};
  const limits = {travel_clearance_mm: 3, xy_feed_mm_min: 60};
  const {isolationComparison} = await import('../ui/src/milling-time.js');
  const report = {checks:{passed:true}, commands:80, millingMotion:motion,
    optimization:{beforeCommands:100,beforeMotion:{...motion,fixedSeconds:69.2},groundToEdge:true,simplifyMm:.004}};
  assert.equal(isolationComparison({},limits),null);
  assert.equal(isolationComparison({...report,checks:{passed:false}},limits),null);
  assert.deepEqual(isolationComparison(report,limits,['$112=120']),{
    commands:'100 → 80',before:'1 min 26 s',after:'26 s',groundToEdge:true,tolerance:'0,004'
  });
  assert.equal(millingSeconds(null, limits), null);
  assert.ok(Math.abs(millingSeconds(motion, limits, ['$112=120']) - 26.275) < 1e-9);
  assert.ok(Math.abs(millingSeconds(motion, limits, ['$112=120'], {approach:.5}) - 21.275) < 1e-9);
  assert.ok(Math.abs(millingSeconds(motion, limits, ['$112=120'], {startXY:[3, 4]}) - 31.275) < 1e-9);
  assert.ok(millingSeconds(motion, {...limits, xy_feed_mm_min: 120}) < millingSeconds(motion, limits));
  assert.equal(formatMillingTime(3671.1), '1 godz. 1 min 11 s');
  assert.equal(formatMillingTime(59.6), '1 min');
  assert.equal(formatMillingTime(null), null);
  assert.equal(projectTime(24), '< 1 min');
  assert.equal(projectTime(3590), '1 godz.');
  assert.equal(projectTime(3700), '1 godz. 2 min');
  const sd = {active:true,phase:'ready',estimatedSeconds:4200,remainingSeconds:4200};
  assert.deepEqual(stageEstimate({sd,live:true,previewSeconds:3600}),{total:'1 godz. 10 min',remaining:null});
  Object.assign(sd,{phase:'running',remainingSeconds:2000});
  assert.equal(stageEstimate({sd,live:true}).remaining,'33 min');
  assert.equal(stageEstimate({sd,live:false}).remaining,null);
  assert.equal(stageEstimate({sd:{...sd,phase:'review'},live:true}).remaining,null);
  assert.equal(stageEstimate({sd:{...sd,phase:'waiting',finishedFiles:1},live:true}).remaining,'33 min');
  assert.equal(stageEstimate({previewSeconds:60}).total,'1 min');
})().catch(error => { console.error(error); process.exitCode = 1; });
