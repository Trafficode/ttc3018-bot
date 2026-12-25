import {projectGrid} from './project-readiness.js';
import {useEffect,useRef,useState} from 'preact/hooks';
import {IconChevronLeft,IconDoorExit,IconFocus2,IconPlayerPlay} from '@tabler/icons-preact';
import {pcbPresets} from './pcb-fields.js';
import {AppSelect} from './AppSelect.jsx';
import {flowApi} from './PcbFlow.jsx';
import {ProjectRecovery} from './ProjectRecovery.jsx';
import {ProjectOperation} from './ProjectOperation.jsx';
import {canEditStock,gridOptions,projectCapabilities,projectCloseBlocker,interruptedProjectReady} from './project-setup.js';
import {outlineSlots} from './outline-preview.js';
import {MobileDisclosure} from './MobileSheet.jsx';
import './project-flow.css';

import {ProjectLibrary,projectName} from './ProjectLibrary.jsx';
import {projectStages} from './project-stages.js';
import {projectProfile,isolationOverlap} from './project-plan.js';
export {projectStages};

function SetupFields({kind,grid,baseGrid,locked,needsStock,thickness,newStock,update,confirmXY,xyReady,xyDisabled,openBoard}){
  const presets=[.3,.4,.5,...pcbPresets.thicknessMm,3];
  if(thickness&&!presets.includes(Number(thickness)))presets.push(Number(thickness));
  const options=presets.sort((a,b)=>a-b).map(mm=>({value:mm,label:mm.toLocaleString('pl-PL',{maximumFractionDigits:4})+' mm'}));
  return <>
    <div class="stock-choice">
      <label id="stock-label" for="project-setup-stock">Grubość laminatu {needsStock&&<small>Wymagane</small>}</label>
      <AppSelect id="project-setup-stock" labelledBy="stock-label" value={thickness} disabled={locked}
        placeholder="Wybierz grubość" options={[...options,{value:'other',label:'Inna grubość…'},
          ...(thickness?[{value:'',label:'Wyczyść wybór'}]:[])]}
        onChange={v=>v==='other'?openBoard():newStock(v)}/>
    </div>
    {kind==='isolation'?<><AppSelect id="stage-density" label="Gęstość siatki Z" disabled={locked}
      options={gridOptions(grid)} value={grid.columns+'x'+grid.rows} onChange={value=>{
        const [columns,rows]=value.split('x').map(Number);
        update({columns,rows});
      }}/>
    <button id="project-setup-xy" type="button" class="stage-zero" aria-label="Ustaw tutaj zero X/Y"
      disabled={xyDisabled} title="Zapisz bieżące położenie jako X=0 i Y=0, bez ruchu osi." onClick={confirmXY}>
      <IconFocus2 size={26} aria-hidden="true"/>Ustaw zero X/Y
      {xyReady&&<small role="status">Ustawiono</small>}
    </button></>:<div class="shared-grid" role="status">
      <strong>Mapa Z <small class={baseGrid?'valid':''}>{baseGrid?'Ze Ścieżek · '+baseGrid.columns+' × '+baseGrid.rows:'Wymagana'}</small></strong>
      <span>{baseGrid?'Jeden pomiar narzędzia przy starcie w X −1, Y −1 mm.':'Zmierz powierzchnię w etapie „Ścieżki”.'}</span>
    </div>}
  </>;
}

export function ProjectPanel({controller,ask,onManual,onPreparing,onMove,onOpenProfiles,onProbeSettings,mobile=false,browsing,setBrowsing,visible=true,refreshRevision=0}){
  const [packages,setPackages]=useState([]),[toolStore,setToolStore]=useState(null);
  const [loadedRun,setRun]=useState(null),[busy,setBusy]=useState(false),[error,setError]=useState('');
  const [preview,setPreview]=useState(null),[sourceError,setSourceError]=useState('');
  const [sourceRevision,setSourceRevision]=useState(0);
  const [through,setThrough]=useState(false);
  const [page,setPage]=useState(null);
  const [interrupted,setInterrupted]=useState(null);
  const sending=useRef(false);
  const cnc=controller.cnc.value, recovery=cnc.project_recovery;
  const workspace=controller.data.value?.panel_workspace;
  const setupId=workspace?.setupId, selected=workspace?.packageId, kind=workspace?.stage||'isolation';
  const activeStage=cnc.project_cycle?.active&&cnc.project_cycle.setupId===setupId;
  const choices=workspace?.profiles||{}, run=loadedRun?.id===setupId?loadedRun:null;
  const thickness=workspace?.thicknessMm==null?'':String(workspace.thicknessMm);
  const grid={columns:workspace?.columns??5,rows:workspace?.rows??5};
  const revision=workspace?.revision, commandRevision=cnc.command_revision;
  function api(url,options){
    if(options?.body) options={...options,body:JSON.stringify({...JSON.parse(options.body),
      workspace_revision:revision,command_revision:commandRevision})};
    return flowApi(controller,url,options);
  }
  async function submit(url,body){
    if(sending.current)return false;
    sending.current=true;setBusy(true);setError('');
    try{
      const result=await(await api(url,{method:'POST',body:JSON.stringify(body)})).json();
      if(result.stageStates)setRun(result);
      return true;
    }catch(cause){setError(cause.message);return false;}
    finally{await controller.refresh(true);sending.current=false;setBusy(false);}
  }
  const update=changes=>submit('/api/pcb-projects/session',{changes,revision});
  const setKind=stage=>{if(stage!==kind)update({stage});};
  const source=packages.find(value=>value.id===selected);
  const cad=source?.files.filter(file=>file.kind==='cad')||[];
  const sourceGeometry=preview?.packageId===selected?preview?.geometry:null;
  const capabilities=projectCapabilities(cad[0]?.machining,sourceGeometry,sourceError);
  const vProfiles=(cnc.calibration_profiles?.profiles||[]).filter(profile=>profile.id!=='default'&&(cnc.preview||profile.model)&&profile.depth!==undefined);
  const available=stage=>stage==='isolation'?vProfiles:(toolStore?.profiles||[]).filter(profile=>!profile.kind||profile.kind===stage);
  const profile=stage=>projectProfile(available(stage),choices[stage]??run?.stageStates?.[stage]?.profile?.id,
    stage==='isolation'?cnc.calibration_profiles?.selected?.id:toolStore?.activeByKind?.[stage],
    stage==='drilling'?capabilities.drilling?.diametersMm:undefined);
  const readyStock=thickness!==''&&Number.isFinite(Number(thickness))&&Number(thickness)>=.3&&Number(thickness)<=3;
  // Keep the correct toolpath visible when resuming an archived job.
  const archived=kind==='isolation'&&(activeStage?cnc.project_cycle:recovery)?.stage==='cleanup';
  const stage=run?.stageStates?.[archived?'cleanup':kind];
  const locked=controller.active.value||busy||!!controller.pending.value;
  const lifecycleBlocker=activeStage
    ? (!controller.known.value||busy||controller.pending.value||interrupted?'Poczekaj na potwierdzenie stanu etapu.':'')
    : projectCloseBlocker(controller,setupId,busy);
  const stockLocked=!!controller.data.value?.cam_preparing||!canEditStock({known:controller.known.value,active:controller.active.value,busy,pending:controller.pending.value,cnc});
  const needsStock=!readyStock&&!recovery;

  useEffect(()=>{
    setPage(null);
  },[visible,browsing,selected,kind]);
  useEffect(()=>{
    setPreview(null);setSourceError('');
    if(!selected)return;
    let alive=true;
    api(`/api/pcb-projects/preview?packageId=${selected}`).then(r=>r.json())
      .then(geometry=>{if(alive)setPreview({packageId:selected,geometry});})
      .catch(cause=>{if(alive)setSourceError(cause.message);});
    return()=>{alive=false;};
  },[selected,sourceRevision,refreshRevision]);
  function confirmXY(){
    if(canSetXY)submit('/api/pcb-projects/xy',{setupId,mode:'set',position:[...cnc.position],confirmed:true});
  }
  async function refreshSources(){
    try{const value=await(await api('/api/library')).json();setPackages(value.packages.filter(item=>!item.corrupt));}
    catch(cause){setError(cause.message);}
  }
  useEffect(()=>{if(controller.known.value)refreshSources();},[controller.known.value,selected,refreshRevision]);
  useEffect(()=>{
    if(!controller.known.value||!visible)return;
    let alive=true,timer;
    async function refresh(){
      try{
        const value=await(await api('/api/pcb-profiles')).json();
        if(alive)setToolStore(value);
      }catch(cause){if(alive)setError(cause.message);}
      finally{if(alive)timer=setTimeout(refresh,2500);}
    }
    refresh();
    return()=>{alive=false;clearTimeout(timer);};
  },[controller.known.value,visible,refreshRevision]);
  useEffect(()=>{
    if(!setupId)return;
    let alive=true,timer;
    async function refresh(){
      try{const value=await(await api('/api/pcb-projects/current')).json();if(alive&&value.id===setupId)setRun(value);}
      catch(cause){if(alive)setError(cause.message);}
      finally{if(alive)timer=setTimeout(refresh,1500);}
    }
    refresh();return()=>{alive=false;clearTimeout(timer);};
  },[setupId,revision,cnc.project_cycle?.phase,refreshRevision]);
  useEffect(()=>{setThrough(false);},[revision]);
  function newStock(value){
    if(value==null||value===thickness)return;
    const number=value===''?null:Number(value);
    if(number!==null&&(!Number.isFinite(number)||number<.3||number>3)){setError('Grubość laminatu musi wynosić 0,3–3 mm.');return;}
    return update({thicknessMm:number});
  }
  const isolationOverlapPercent=isolationOverlap(workspace,profile('isolation'));
  const isolation={isolationPasses:isolationOverlapPercent?2:1,isolationOverlapPercent,overcutMm:workspace?.overcutMm??0};
  function prepare(stageId){
    const chosen=profile(stageId);
    if(!source||!readyStock||!chosen||!setupId)return;
    if(stageId==='isolation'&&!chosen.model)return;
    submit('/api/pcb-projects/prepare',{packageId:selected,setupId,stage:stageId,thicknessMm:Number(thickness),
      profileId:chosen.id,fingerprint:chosen.fingerprint,confirmedThroughCut:through,...(stageId==='isolation'?isolation:{})});
  }
  const stopReported=interruptedProjectReady(controller,interrupted);
  useEffect(()=>{
    if(!interrupted)return;
    const cycle=cnc.project_cycle;
    if(!visible||browsing||!controller.known.value||cycle?.id!==interrupted||cycle.setupId!==setupId||
        (!cycle.active&&cycle.phase!=='stopped')||cnc.project_sd?.phase==='stop_unconfirmed'){
      setInterrupted(null);
    }else if(stopReported){
      setInterrupted(null);
      setBrowsing(true);
      requestAnimationFrame(()=>document.getElementById('tab-file')?.focus());
    }
  },[interrupted,stopReported,visible,browsing,setupId,controller.known.value,cnc.project_cycle?.id,
    cnc.project_cycle?.phase,cnc.project_sd?.phase]);
  function interruptProduction(){
    if(lifecycleBlocker||sending.current)return;
    if(activeStage){
      const cycleId=cnc.project_cycle.id;
      ask('project_interrupt',{setup_id:setupId,cycle_id:cycleId,confirmed:true,onInterrupted:()=>setInterrupted(cycleId)});
      return;
    }
    ask('project_close',{setupId,execute:async()=>{
      if(await update({closeProject:true})){
        setBrowsing(true);
        controller.info('Przerwano produkcję. Historia płytki została zachowana.');
        requestAnimationFrame(()=>document.getElementById('project-picker')?.focus());
      }
    }});
  }
  useEffect(()=>{onPreparing?.(busy||Object.values(run?.stageStates||{}).some(value=>value.state==='running'));},[busy,run]);

  const savedRecovery=recovery&&<ProjectRecovery controller={controller} recovery={recovery} ask={ask}/>;
  const recoveryView=mobile&&recovery?<MobileDisclosure label="Przerwany etap" title="Wznowienie etapu" icon={IconPlayerPlay}
    value={`${recovery.finished} / ${recovery.total}`} alert visible={visible}>{savedRecovery}</MobileDisclosure>:savedRecovery;
  if(!source||browsing){
    const latest=new Map();for(const item of packages){const key=item.project.id;if(!latest.has(key))latest.set(key,item);}
    const projects=[...latest.values()];
    if(source&&!projects.includes(source))projects.unshift(source);
    return <ProjectLibrary controller={controller} projects={projects} source={source} activeStage={activeStage}
      geometry={sourceGeometry} sourceError={sourceError} capabilities={capabilities} workspace={workspace} saving={busy}
      locked={locked||!!recovery||!controller.known.value||controller.data.value?.cam_preparing}
      visible={visible} onChoose={packageId=>update({packageId})} onPrepare={()=>setBrowsing(false)}
      available={available} profile={profile} onProfile={(profileStage,profileId)=>update({profileStage,profileId})}
      onRefresh={()=>{setError('');refreshSources();setSourceRevision(v=>v+1);}} onManual={onManual}>
      {recoveryView}
      {error&&<p role="alert">{error}</p>}
    </ProjectLibrary>;
  }
  const chosen=profile(kind);
  const capability=capabilities[kind];
  const draft=kind==='isolation'&&chosen&&!chosen.model;
  const profileError=draft?'Szkic frezu V. Przygotowanie CAM wymaga kalibracji na stanowisku.':
    (kind!=='isolation'&&toolStore?.error) || (!chosen?'Brak przygotowanego profilu dla tego etapu.':kind==='drilling'&&chosen.values?.drillOverrunMm===undefined?'Profil wiercenia wymaga aktualizacji przed użyciem.':'');
  const canSetXY=controller.manualReady.value&&!busy&&!!setupId&&
    Array.isArray(cnc.position)&&cnc.position.length===3&&cnc.position.every(Number.isFinite)&&
    !recovery;
  const baseGrid=projectGrid(cnc,workspace);
  const setup=<SetupFields {...{kind,grid,baseGrid,needsStock,thickness,newStock,update,confirmXY}}
    locked={stockLocked||!!recovery} xyReady={!!run?.xyReady}
    xyDisabled={!canSetXY}
    openBoard={()=>setPage({id:'custom',target:'stock'})}/>;
  const customStock=<form class="custom-stock" onSubmit={async event=>{
    event.preventDefault();
    const value=event.currentTarget.elements.stock.value;
    if(value===thickness||await newStock(value))setPage(null);
  }}>
    <label for="stage-field-stock">Zmierzona grubość laminatu w mm</label>
    <input id="stage-field-stock" name="stock" type="number" inputMode="decimal" min="0.3" max="3" step="0.01"
      defaultValue={thickness} required placeholder="0,30–3,00" disabled={stockLocked||!!recovery}/>
    {error&&<p role="alert">{error}</p>}
    <button class="primary" type="submit" disabled={stockLocked||!!recovery}>Zapisz grubość</button>
  </form>;
  const throughControl=kind==='outline'&&chosen?.values?.retention==='through'&&<label class="cam-confirm"><input type="checkbox" checked={through} disabled={locked} onChange={e=>setThrough(e.currentTarget.checked)}/><span>Mocowanie utrzyma PCB po wycięciu na wylot.</span></label>;
  return <section class="pcb-preparation" aria-label="Przygotowanie PCB">
    <div class="prep-title">
      <button type="button" aria-label="Wróć do projektów" class="prep-back" disabled={locked} onClick={()=>setBrowsing(true)}><IconChevronLeft size={24}/></button>
      <h2>{projectName(source)}</h2>
      <button type="button" class="prep-interrupt" aria-label="Przerwij produkcję" aria-haspopup="dialog"
        title={lifecycleBlocker||'Przerwij produkcję'} disabled={!!lifecycleBlocker} onClick={interruptProduction}>
        <IconDoorExit size={20} aria-hidden="true"/><span>Przerwij<span> produkcję</span></span>
      </button>
    </div>
    {!!interrupted&&!stopReported&&<p role="status">Oczekiwanie na potwierdzenie zatrzymania etapu…</p>}
    {recoveryView}
    <nav class="prep-tabs" aria-label="Etapy PCB" role="tablist">{projectStages.map(({id,label,icon:Icon},index)=><button type="button" id={`stage-${id}`} role="tab" tabIndex={kind===id?0:-1} aria-selected={kind===id} aria-controls="project-stage-panel" disabled={(locked||!!recovery)&&kind!==id} onClick={()=>setKind(id)} onKeyDown={event=>{if(locked||recovery)return;const target=event.key==='Home'?0:event.key==='End'?projectStages.length-1:event.key==='ArrowRight'?(index+1)%projectStages.length:event.key==='ArrowLeft'?(index+projectStages.length-1)%projectStages.length:null;if(target!==null){event.preventDefault();setKind(projectStages[target].id);document.getElementById(`stage-${projectStages[target].id}`)?.focus();}}}><Icon size={22} aria-hidden="true"/><strong>{label}</strong></button>)}</nav>
    <div id="project-stage-panel" role="tabpanel" aria-labelledby={`stage-${kind}`}>
      {cad.length!==1&&<p role="alert">Prześlij z Tractora jedną paczkę projektu PCB.</p>}
      <ProjectOperation key={`${setupId}-${kind}`}
        {...{controller,ask,api,setupId,stage,busy,grid,isolation,through,sourceGeometry,sourceError,thickness,capability,
          profileError,onMove,mobile,visible,throughControl,onProbeSettings,setup,page,setPage,customStock,workspace}}
        stageId={kind} side={source.project.side} xyReady={!!run?.xyReady}
        baseGrid={baseGrid} platedSlots={outlineSlots(cad[0]?.machining,source.project.side,sourceGeometry)}
        profile={chosen} prepare={()=>prepare(kind)} onChooseProfile={()=>{
          if(!available(kind).length){onOpenProfiles(kind);return;}
          setBrowsing(true);
          requestAnimationFrame(()=>document.getElementById('plan-'+kind)?.focus());
        }}
        onReloadSource={()=>setSourceRevision(value=>value+1)}/>
      {error&&<p role="alert">{error}</p>}
    </div>
  </section>;
}
