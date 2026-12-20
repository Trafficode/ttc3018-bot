const assert = require('node:assert/strict');
(async () => {
  const {parkAction,parkHint}=await import('../ui/src/sd-park-recovery.js');
  const plan={mode:'mark',file:'A.NC',nextFile:'B.NC',mapId:'map',first:1,last:2,next:3,position:[0,0,2]};
  const sd={active:true,id:'cycle',phase:'running',parkRecovery:plan};
  const offline={project_sd:sd,connected:false};
  const mark=parkAction(sd);
  assert.equal(mark.action,'project_sd_mark_park');
  assert.equal(mark.valid(offline),true);
  assert.equal(mark.valid({...offline,connected:true}),false);
  assert.equal(mark.payload.position,undefined);
  assert.match(mark.description,/1–2/);
  assert.equal(Object.keys(mark.checks).length,3);
  assert.equal(parkAction({...sd,parkRecovery:null}),null);
  assert.equal(parkAction({...sd,parkRecovery:{...plan,mode:'marked'}}),null);
  assert.match(parkHint({...sd,parkRecovery:{...plan,mode:'marked'}}),/zapisany/);
  const review={...sd,phase:'review',parkRecovery:{...plan,mode:'restore',witnessId:'witness'}};
  const restore=parkAction(review);
  const live={connected:true,fresh:true,state:'Idle',transport:'wifi',probe_triggered:false,project_sd:review};
  assert.equal(restore.action,'project_sd_restore_park');
  assert.equal(restore.valid(live),true);
  for(const change of [{state:'Run'},{transport:'usb'},{fresh:false},{probe_triggered:true},
    {project_sd:sd},{project_sd:{...review,id:'different'}},
    {project_sd:{...review,parkRecovery:{...review.parkRecovery,witnessId:'stale'}}}]){
    assert.ok(!restore.valid({...live,...change}));
  }
  assert.equal(parkAction({...sd,parkRecovery:{...plan,mode:'verify'}}).label,'Sprawdź G54');
  console.log('SD parking: offline witness, verified recovery and stale dialog guards PASS');
})().catch(error=>{console.error(error);process.exitCode=1;});
