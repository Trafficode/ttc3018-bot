const assert = require('node:assert/strict');

(async () => {
  const {formatMillingTime, millingSeconds, projectTime, stageEstimate} = await import('../ui/src/milling-time.js');
  const motion = {fixedSeconds: 9.2, xyTravelMm: 5, fixedRapidZMm: .15,
    entries: 2, entrySecondsPerMm: 3, firstXY: [0, 0]};
  const limits = {travel_clearance_mm: 3, xy_feed_mm_min: 60};
  const {mechanicalChoices,travelFields,updateMechanical}=await import('../ui/src/mechanical-motion.js');
  const drill={drillFeed:20,clearanceMm:1,travel:150,rapidZ:500,approach:.1};
  const drillMotion={fixedSeconds:12.8,entries:2,entrySecondsPerMm:6,fixedRapidZMm:3.6,
    firstXY:[0,0],xyTravelMm:10};
  const duration=(settings,info=[])=>millingSeconds(drillMotion,limits,info,{toolValues:settings});
  assert.ok(Math.abs(duration(drill)-(12.8+.6+4+7.4*60/500))<1e-8);
  assert.ok(Math.abs(duration(drill,['$112=200'])-(12.8+.6+4+7.4*60/200))<1e-8);
  assert.ok(Math.abs(duration({...drill,approach:0})-(12.8+6+4+5.6*60/500))<1e-8);
  assert.equal(duration({clearanceMm:1,drillFeed:20}),millingSeconds(drillMotion,limits));
  const outline={outlineDepthMode:'remaining',millPlunge:20,clearanceMm:1,travel:150,rapidZ:500,approach:.1};
  assert.equal(duration(outline),duration(drill));
  assert.equal(duration({...outline,approach:0}),duration({...drill,approach:0}));
  assert.equal(updateMechanical({...outline,rapidZ:25},'millPlunge','30').approach,0);
  assert.equal(updateMechanical({...outline,approach:1,clearanceMm:2},'clearanceMm',1).approach,0);
  assert.ok(mechanicalChoices(travelFields[3],{...outline,millPlunge:30,rapidZ:25,drillFeed:''})
    .every(opt=>Number(opt.value)===0));
  assert.equal(updateMechanical({...drill,rapidZ:25},'drillFeed','30').approach,0);
  assert.equal(updateMechanical({...drill,clearanceMm:2,approach:1},'clearanceMm',1).approach,0);
  assert.ok(mechanicalChoices(travelFields[3],drill).every(opt=>Number(opt.value)<1));
  assert.ok(mechanicalChoices(travelFields[0],drill).every(opt=>Number(opt.value)>=1));
  const first={...limits,travel_clearance_mm:1,isolation_rapid_z:100,isolation_approach_mm:.1};
  const last={...first,travel_clearance_mm:2,isolation_rapid_z:200,xy_feed_mm_min:120};
  const multi={...motion,sections:[{motion,travel:first,lastXY:[3,4]},{motion,travel:last,lastXY:[0,1]}]};
  assert.equal(millingSeconds(multi,limits,[],{isolation:true,startXY:[1,0]}),
    millingSeconds(motion,first,[],{isolation:true,startXY:[1,0]})+60/200+
    millingSeconds(motion,last,[],{isolation:true,startXY:[3,4]}));
  const {isolationComparison} = await import('../ui/src/milling-time.js');
  const report = {checks:{passed:true}, commands:80, millingMotion:motion,
    optimization:{beforeCommands:100,beforeMotion:{...motion,fixedSeconds:69.2},groundToEdge:true,simplifyMm:.004}};
  assert.equal(isolationComparison({},limits),null);
  assert.equal(isolationComparison({...report,checks:{passed:false}},limits),null);
  assert.deepEqual(isolationComparison(report,limits,['$112=120']),{
    commands:'100 → 80',before:'1 min 26 s',after:'26 s',groundToEdge:true,tolerance:'0,004'
  });
  assert.equal(millingSeconds(null, limits), null);
  const {travelChoices,probeSettings,mapReach}=await import('../ui/src/probe-settings.js');
  const saved=probeSettings({probe_settings:{travel_clearance_mm:1,xy_feed_mm_min:100,
    isolation_rapid_z:100,isolation_approach_mm:.1}});
  const single={fixedSeconds:.3,xyTravelMm:0,fixedRapidZMm:.1,entries:1,entrySecondsPerMm:3,firstXY:[3,4]};
  const estimate=(info=[],options={})=>millingSeconds(single,saved,info,{isolation:true,...options});
  assert.ok(Math.abs(estimate()-1.8)<1e-8);
  assert.ok(Math.abs(estimate([], {startXY:[0,0]})-4.8)<1e-8);
  assert.ok(Math.abs(estimate(['$112=50'])-3)<1e-8);
  assert.ok(Math.abs(estimate([],{isolation:false})-3.52)<1e-8);
  const choices=(key,values=saved)=>travelChoices(key,values,saved,'mm').map(opt=>Number(opt.value));
  assert.deepEqual(choices('map_clearance_mm'),[.5,.6,.7,.8,.9,1,1.1,1.2]);
  assert.deepEqual(choices('map_travel_mm_min'),choices('xy_feed_mm_min'));
  for(const height of choices('map_clearance_mm')){
    const reach=mapReach(height);
    assert.ok(reach.travel<=1.4 && reach.drop<=.4 && reach.drop>=.2);
  }
  assert.deepEqual(mapReach(1.2),{travel:1.4,drop:.2});
  assert.deepEqual(mapReach(1),{travel:1.4,drop:.4});
  assert.deepEqual(choices('isolation_approach_mm'),[0,.05,.1,.15,.2,.25,.3,.4,.5,.75]);
  assert.deepEqual(choices('isolation_approach_mm',{...saved,isolation_rapid_z:0}),[0]);
  assert.equal(choices('isolation_rapid_z').at(-1),1000);
  assert.equal(choices('travel_clearance_mm').length,16);
  assert.equal(choices('xy_feed_mm_min').length,12);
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
