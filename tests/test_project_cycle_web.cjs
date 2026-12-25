const assert=require('node:assert/strict');
(async()=>{
  const {createController}=await import('../ui/src/controller.js');
  const {projectCloseBlocker,interruptedProjectReady}=await import('../ui/src/project-setup.js');
  const clock={setTimeout(){},clearTimeout(){}};
  for (const transport of ['wifi','usb']) {
    const actions=[];
    const status={control_token:'fixture',cnc:{connected:true,fresh:true,transport,state:'Idle',
      position:[0,0,1],job:{state:'empty'},z_probe:{active:false},project_cycle:null}};
    const fetcher=async(url,options={})=>{
      if(options.body){actions.push(JSON.parse(options.body));return {ok:true,json:async()=>({})};}
      return {ok:true,json:async()=>structuredClone(status)};
    };
    const first=createController(fetcher,clock);
    status.panel_workspace={setupId:'board',revision:'one'};
    await first.refresh();
    const canClose=()=>!projectCloseBlocker(first,'board');
    let closed=0;
    const confirmClose=()=>first.confirmedSend({action:'project_close'},first.snapshot(),canClose,async()=>{closed++;});
    assert.equal(canClose(),true);
    assert.ok(projectCloseBlocker(first,'other'));
    assert.ok(projectCloseBlocker(first,'board',true));
    for(const patch of [{project_recovery:{id:'saved'}},{project_sd:{active:true}},
      {state:'Jog'},{fresh:false},{project_cycle:{active:true,phase:'probing'}}]){
      const saved=structuredClone(status.cnc);
      Object.assign(status.cnc,patch);
      assert.equal(await confirmClose(),false);
      assert.equal(canClose(),false);
      status.cnc=saved;
      await first.refresh();
    }
    status.cam_preparing=true;
    assert.equal(await confirmClose(),false);
    status.cam_preparing=false;
    status.panel_workspace.revision='two';
    assert.equal(await confirmClose(),false,'changed workspace invalidates a previous confirmation');
    assert.equal(closed,0);
    assert.equal(await confirmClose(),true);
    assert.equal(closed,1);
    assert.deepEqual(actions,[],'closing a board sends no machine command');
    await first.confirmedSend({action:'project_execute'},first.snapshot(),()=>first.manualReady.value,async()=>{
      status.cnc.project_cycle={id:'cycle',active:true,phase:'probing'};
      status.cnc.z_probe={active:true,state:'starting'};
    });
    first.stop();
    status.cnc.project_cycle.phase='cutting';
    status.cnc.z_probe={active:false,state:'completed'};
    status.cnc.job={id:'cut',state:'running',acknowledged:10};
    const reopened=createController(fetcher,clock);
    reopened.start();await new Promise(setImmediate);
    assert.deepEqual(actions,[]);
    assert.equal(reopened.cnc.value.project_cycle.id,'cycle');
    assert.equal(reopened.job.value.acknowledged,10);
    assert.match(reopened.notice.value.text,/RPi wykonuje program/);
    await reopened.send({action:'job_pause',job_id:'cut'},true);
    await reopened.send({action:'job_stop'},true);
    assert.deepEqual(actions.map(p=>p.action),['job_pause','project_cycle_stop']);
    const interrupt={action:'project_interrupt',cycle_id:'cycle',setup_id:'board',confirmed:true};
    status.cnc.project_cycle.setupId='board';
    await reopened.refresh();
    const live=reopened.snapshot(interrupt.action);
    status.cnc.project_cycle.id='different';
    assert.equal(await reopened.confirmedSend(interrupt,live,()=>true),false);
    assert.equal(actions.length,2,'stale dialog cannot interrupt a different cycle');
    status.cnc.project_cycle.id='cycle';
    await reopened.refresh();
    status.cnc.position=[3,2,1];
    assert.equal(await reopened.confirmedSend(interrupt,live,()=>true),true);
    assert.deepEqual(actions.at(-1),interrupt,'only interrupt tolerates movement within the same cycle');
    const returned=async()=>{await reopened.refresh();return interruptedProjectReady(reopened,'cycle');};
    assert.equal(await returned(),false);
    status.cnc.project_cycle={id:'cycle',setupId:'board',active:false,phase:'stopped'};
    assert.equal(await returned(),false,'wait for job stop');
    status.cnc.job.state='stopped';
    status.cnc.project_sd={active:true,phase:'stop_unconfirmed'};
    assert.equal(await returned(),false);
    status.cnc.project_sd=null;
    status.cnc.state='Run';
    assert.equal(await returned(),false);
    status.cnc.state='Idle';
    status.cnc.project_recovery={id:'saved'};
    assert.equal(await returned(),true,'keep the saved checkpoint on return');
    assert.equal(interruptedProjectReady(reopened,'other'),false);
    assert.equal(actions.length,3,'no automatic command after stop');
    status.cnc.project_recovery=null;
    status.cnc.project_cycle={id:'cycle',active:false,phase:'completed'};
    status.cnc.job.state='completed';
    const finished=createController(fetcher,clock);
    await finished.refresh();
    assert.match(finished.notice.value.text,/Etap PCB zakończony/);
    reopened.stop();
  }
  const sdStatus={control_token:'fixture',cnc:{connected:false,fresh:false,job:{state:'empty'},
    project_sd:{active:true,phase:'running',retryEnabled:true,finishSignalAt:null}}};
  const sdPanel=createController(async()=>({ok:true,json:async()=>structuredClone(sdStatus)}),clock);
  await sdPanel.refresh();
  assert.equal(sdPanel.notice.value.tone,'warning');
  assert.match(sdPanel.notice.value.text,/Sterownik może nadal wykonywać plik/);
  sdStatus.cnc.project_sd.finishSignalAt=1234;
  await sdPanel.refresh();
  assert.equal(sdPanel.notice.value.tone,'warning');
  assert.match(sdPanel.notice.value.text,/Zapisano sygnał końca pliku SD/);
  sdStatus.cnc.project_sd={id:'measure',active:true,phase:'reconnecting',retryEnabled:true};
  await sdPanel.refresh();
  assert.match(sdPanel.notice.value.text,/ponawia Wi-Fi przed startem/);
  sdStatus.cnc.connected=true;
  sdStatus.cnc.fresh=true;
  await sdPanel.refresh();
  assert.match(sdPanel.notice.value.text,/sprawdza pozycję i pomiar Z/);
  console.log('Project cycle: observation, pause, stop and SD finish verification after Wi-Fi loss');
})().catch(error=>{console.error(error);process.exitCode=1;});
