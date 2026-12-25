const assert = require('node:assert/strict');

(async()=>{
  const {estimateRequest,planSeconds,planTime,projectProfile,totalTime} =
    await import('../ui/src/project-plan.js');
  const file={id:'file',fingerprint:'v1',values:{drillDiameterMm:0}};
  const small={id:'small',fingerprint:'v2',values:{drillDiameterMm:.8}};
  assert.equal(projectProfile([file,small],null,'small',[1]),file);
  assert.equal(projectProfile([file,small],'small',null,[1]),small);
  assert.equal(projectProfile([file,small],'deleted','file',[1]),undefined);
  assert.equal(projectProfile([file,small],null,'small',[.8]),small);
  assert.equal(projectProfile([file,small],null,'small',[.8,1]),file);
  const workspace={packageId:'pcb',overlap:50,overcutMm:.1,thicknessMm:null};
  const request=estimateRequest(workspace,'drilling',file);
  assert.equal(JSON.parse(request).settings,1.5);
  assert.equal(estimateRequest({...workspace,stage:'outline'},'drilling',file),request);
  assert.notEqual(estimateRequest({...workspace,packageId:'next'},'drilling',file),request);
  assert.notEqual(estimateRequest(workspace,'drilling',{...file,fingerprint:'v3'}),request);
  assert.notEqual(estimateRequest({...workspace,thicknessMm:1},'drilling',file),request);
  assert.deepEqual(JSON.parse(estimateRequest(workspace,'isolation',file)).settings,[50,.1]);
  for(const isolation_overlap_percent of [0,50,75]) {
    const tool={...file,isolation_overlap_percent};
    assert.deepEqual(JSON.parse(estimateRequest(workspace,'isolation',tool)).settings,
      [isolation_overlap_percent,.1], 'A saved V-bit takes priority over legacy board width, including zero');
  }
  const motion={fixedSeconds:5,entries:1,entrySecondsPerMm:3,xyTravelMm:3,
    fixedRapidZMm:1,firstXY:[3,4]};
  const seconds=planSeconds([motion],'drilling',file,{});
  assert.ok(seconds>5);
  assert.equal(planSeconds([motion,motion],'drilling',file,{}),seconds*2);
  assert.ok(planSeconds([motion],'drilling',{values:{rapidZ:300,travel:200,
    approach:.1,clearanceMm:1}}, {})<seconds);
  assert.equal(planSeconds([], 'drilling', file, {}),null);
  const {firstPass}=await import('../ui/src/profile-motion.js');
  const path={...motion,strokes:[{xy:[0,0,1000000,0,1000000,1000000],turns:[[1,1]]}]};
  const continuous={cut_passes:[firstPass()]};
  const first=planSeconds([path],'isolation',continuous,{});
  assert.ok(first>30);
  assert.ok(planSeconds([path],'isolation',{...continuous,motion:{acceleration:1}},{})>first);
  assert.ok(planSeconds([path],'isolation',continuous,{info:['$112=25']})>first);
  assert.equal(planSeconds([path],'isolation',{cut_passes:[{...firstPass(),stop_before:true}]},{}),
    planSeconds([motion],'isolation',continuous,{}));
  assert.equal(totalTime([{seconds},{seconds:null}]),null);
  assert.equal(totalTime([{seconds},{skipped:true},{seconds}]),seconds*2);
  assert.equal(totalTime([{seconds:80},{seconds:16},{seconds:55}]),151);
  assert.equal(planTime(null),'—');
  assert.equal(planTime(151),'≈ 3 min');
  console.log('Project profile selection, timing and incomplete totals passed.');
})();
