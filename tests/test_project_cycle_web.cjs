const assert=require('node:assert/strict');
(async()=>{
  const {createController}=await import('../ui/src/controller.js');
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
    await first.refresh();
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
