const assert = require('node:assert/strict');
(async () => {
  const {canEditStock,projectCapabilities,cleanupMapId,projectActionLabel} = await import('../ui/src/project-setup.js');
  const ready = {known:true, active:false, busy:false, pending:null,
    cnc:{connected:true, fresh:true, state:'Idle'}};
  assert.equal(canEditStock(ready), true, 'connected idle CNC allows measured thickness');
  assert.equal(canEditStock({...ready, cnc:{connected:false}}), true);
  for (const change of [{known:false}, {active:true}, {busy:true}, {pending:'probe'},
    {cnc:{...ready.cnc, fresh:false}}, ...['Run','Hold','Alarm','Jog','Home','Unknown']
      .map(state => ({cnc:{...ready.cnc, state}}))]) {
    assert.equal(canEditStock({...ready, ...change}), false, JSON.stringify(change));
  }
  const holes=Array.from({length:17},(_,i)=>({point:[i,2],diameterMm:1}));
  const preview={holes,mountingHoles:[{diameterMm:3},{diameterMm:3}]};
  assert.deepEqual(projectCapabilities(undefined,preview).drilling,
    {available:true,count:17,diametersMm:[1]},'V2 preview supplies THT without changing package ID');
  const explicit={stages:{drilling:{available:false,reason:'unsupported'}}};
  assert.equal(projectCapabilities(explicit,preview).drilling,explicit.stages.drilling);
  for(const source of [null,{...preview,holes:[]},{holes:[{point:[0,1]}]}, {mountingHoles:holes}])
    assert.equal(projectCapabilities(null,source).drilling.available,false);
  assert.equal(projectCapabilities(null,preview,'preview failed').drilling.available,false);
  const cnc={
    job:{id:'job',state:'completed',pcb_flow:{id:'tracks',kind:'isolation',projectSetupId:'p',datumId:'d'}},
    project_datum:{setupId:'p',id:'d'},
    surface_map:{id:'map',job_id:'job',state:'completed',valid:true,completed:25,total:25,area:{X:[0,50],Y:[0,38]}}
  };
  const cleanup={state:'ready',baseCamId:'tracks',report:{boundsMm:{X:[17,48],Y:[5,33]}}};
  const reuse=cleanupMapId(cnc,'p',cleanup);
  assert.equal(reuse,'map');
  assert.equal(projectActionLabel('sd',reuse),'Przygotuj SD');
  assert.equal(projectActionLabel('sd',undefined),'Zmierz Z dla SD');
  assert.equal(projectActionLabel('stream',reuse),'Wykonaj etap');
  for(const patch of [{valid:false},{completed:24},{job_id:'other'},{mechanical:true},{perimeterOnly:true},
    {state:'stopped'},{area:{X:[0,45],Y:[0,38]}}])
    assert.equal(cleanupMapId({...cnc,surface_map:{...cnc.surface_map,...patch}},'p',cleanup),null);
  assert.equal(cleanupMapId(cnc,'other',cleanup),null);
  assert.equal(cleanupMapId(cnc,'p',{...cleanup,baseCamId:'other'}),null);
  assert.equal(cleanupMapId({...cnc,job:{...cnc.job,state:'loaded'}},'p',cleanup),null);
  console.log('PCB setup, V2 drills, cleanup map and SD confirmation PASS');
})().catch(error => { console.error(error); process.exitCode = 1; });
