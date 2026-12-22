import {useEffect,useRef,useState} from 'preact/hooks';
import {IconAlertCircleFilled,IconBrush,IconCircuitGround,IconGridDots,IconCut,IconChevronLeft,IconDotsVertical,IconDoorExit,IconRefresh,IconFileImport,IconFolder,IconFocus2,IconPlayerPlay} from '@tabler/icons-preact';
import {PcbNumber} from './PcbField.jsx';
import {AppSelect} from './AppSelect.jsx';
import {flowApi} from './PcbFlow.jsx';
import {ProjectRecovery} from './ProjectRecovery.jsx';
import {ProjectOperation} from './ProjectOperation.jsx';
import {canEditStock,projectCapabilities} from './project-setup.js';
import {outlineSlots} from './outline-preview.js';
import {MobileDisclosure,MobileRow,MobileSheet} from './MobileSheet.jsx';
import './project-flow.css';

export const projectStages=[{id:'isolation',label:'Ścieżki',title:'Frezowanie izolacyjne',icon:IconCircuitGround},
  {id:'cleanup',label:'Czyszczenie',title:'Usuwanie wysp miedzi',icon:IconBrush},
  {id:'drilling',label:'Otwory',title:'Otwory THT',icon:IconGridDots},
  {id:'outline',label:'Obrys',title:'Wycięcie PCB',icon:IconCut}];
const phaseText=stage=>stage?.report?.cleanup?.removed===0?'Do pominięcia':stage?.done?'Wykonano':stage?.stale?'Do przygotowania':stage?.state==='running'?'Przygotowanie':stage?.zReady?'Z gotowe':stage?.state==='ready'?(stage.report?.cleanup?'Podgląd gotowy':stage.report?.padTrimReview?.requiresAcceptance?'Zmiana padów':'Pomiar Z'):stage?.state==='failed'||stage?.state==='blocked'?'Problem':'Do wykonania';

export function ProjectPanel({controller,ask,onManual,onPreparing,onMove,onOpenProfiles,onProbeSettings,mobile=false,mobileBrowsing,onMobileBrowsing,visible=true,refreshRevision=0}){
  const [packages,setPackages]=useState([]),[toolStore,setToolStore]=useState(null);
  const [loadedRun,setRun]=useState(null),[busy,setBusy]=useState(false),[error,setError]=useState('');
  const [desktopBrowsing,setDesktopBrowsing]=useState(true);
  const browsing=mobile?mobileBrowsing:desktopBrowsing;
  const setBrowsing=mobile?onMobileBrowsing:setDesktopBrowsing;
  const [preview,setPreview]=useState(null),[sourceError,setSourceError]=useState('');
  const [sourceRevision,setSourceRevision]=useState(0);
  const [through,setThrough]=useState(false);
  const [setupPage,setSetupPage]=useState(null);
  const [projectOptions,setProjectOptions]=useState(false);
  const sending=useRef(false);
  const cnc=controller.cnc.value, recovery=cnc.project_recovery;
  const workspace=controller.data.value?.panel_workspace;
  const setupId=workspace?.setupId, selected=workspace?.packageId, kind=workspace?.stage||'isolation';
  const sdSupported=Object.prototype.hasOwnProperty.call(cnc,'project_sd');
  const delivery=sdSupported&&workspace?.delivery==='sd'?'sd':'stream';
  const activeStage=cnc.project_cycle?.active&&cnc.project_cycle.setupId===setupId;
  const choices=workspace?.profiles||{}, run=loadedRun?.id===setupId?loadedRun:null;
  const thickness=workspace?.thicknessMm==null?'':String(workspace.thicknessMm);
  const grid={columns:workspace?.columns??5,rows:workspace?.rows??5};
  const isolationOverlapPercent=workspace?.overlap??0;
  const isolation={isolationPasses:isolationOverlapPercent?2:1,isolationOverlapPercent,overcutMm:workspace?.overcutMm??0};
  const cleanup=workspace?.cleanup??{depthMm:.1,feed:60,plunge:20,maxWidthMm:.15,maxAreaMm2:.25,passes:1};
  const base=run?.stageStates?.isolation;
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
  async function chooseProject(id){
    if(!id){setBrowsing(true);return;}
    if(id===selected||await update({packageId:id}))setBrowsing(false);
  }
  const setKind=stage=>{if(stage!==kind)update({stage});};
  const source=packages.find(value=>value.id===selected);
  const cad=source?.files.filter(file=>file.kind==='cad')||[];
  const sourceGeometry=preview?.packageId===selected?preview?.geometry:null;
  const capabilities=projectCapabilities(cad[0]?.machining,sourceGeometry,sourceError);
  const vProfiles=(cnc.calibration_profiles?.profiles||[]).filter(profile=>profile.model&&profile.depth!==undefined);
  const available=stage=>stage==='isolation'?vProfiles:(toolStore?.profiles||[]).filter(profile=>!profile.kind||profile.kind===stage);
  const profile=stage=>available(stage).find(value=>value.id===(choices[stage]??run?.stageStates?.[stage]?.profile?.id)) || available(stage).find(value=>value.id===(stage==='isolation'?cnc.calibration_profiles?.selected?.id:toolStore?.activeByKind?.[stage])) || available(stage)[0];
  const readyStock=thickness!==''&&Number.isFinite(Number(thickness))&&Number(thickness)>=.3&&Number(thickness)<=3;
  const stage=run?.stageStates?.[kind];
  const locked=controller.active.value||busy||!!controller.pending.value;
  const lifecycleBlocker=recovery?'Najpierw dokończ etap lub usuń zapis w „Przerwany etap”.':
    controller.active.value?'Użyj „Stop etapu”, jeśli chcesz przerwać trwającą pracę.':
    !controller.connectReady.value||busy||controller.data.value?.cam_preparing?'Poczekaj na bezczynność frezarki.':'';
  const stockLocked=!canEditStock({known:controller.known.value,active:controller.active.value,busy,pending:controller.pending.value,cnc});
  const needsXY=!run?.xyReady&&!recovery;
  const needsStock=!readyStock&&!recovery;

  useEffect(()=>{
    if(!visible||browsing||!setupId){setSetupPage(null);setProjectOptions(false);}
  },[visible,browsing,setupId]);
  useEffect(()=>{
    setPreview(null);setSourceError('');
    if(!selected||browsing)return;
    let alive=true;
    api(`/api/pcb-projects/preview?packageId=${selected}`).then(r=>r.json())
      .then(geometry=>{if(alive)setPreview({packageId:selected,geometry});})
      .catch(cause=>{if(alive)setSourceError(cause.message);});
    return()=>{alive=false;};
  },[selected,browsing,sourceRevision]);
  function confirmXY(){
    if(controller.manualReady.value&&setupId)submit('/api/pcb-projects/xy',{setupId,mode:'set',position:[...cnc.position],confirmed:true});
  }
  async function refreshSources(){
    try{const value=await(await api('/api/library')).json();setPackages(value.packages.filter(item=>!item.corrupt));}
    catch(cause){setError(cause.message);}
  }
  useEffect(()=>{if(controller.known.value)refreshSources();},[controller.known.value,selected,refreshRevision]);
  useEffect(()=>{let alive=true;async function refresh(){if(!controller.known.value)return;try{const value=await(await api('/api/pcb-profiles')).json();if(alive)setToolStore(value);}catch(cause){if(alive)setError(cause.message);}}refresh();const timer=setInterval(refresh,2500);return()=>{alive=false;clearInterval(timer);};},[]);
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
    update({thicknessMm:number});
  }
  function prepare(stageId){
    const chosen=profile(stageId==='cleanup'?'isolation':stageId);
    if(!source||!readyStock||!chosen||!setupId)return;
    submit('/api/pcb-projects/prepare',{packageId:selected,setupId,stage:stageId,thicknessMm:Number(thickness),
      profileId:chosen.id,fingerprint:chosen.fingerprint,confirmedThroughCut:through,...(stageId==='cleanup'?{...isolation,cleanup}:stageId==='isolation'?isolation:{})});
  }
  function changeBoard(finish){
    if(lifecycleBlocker||!setupId)return;
    setProjectOptions(false);
    ask(finish?'project_close':'project_restart',{execute:async()=>{
      if(await update(finish?{closeProject:true}:{newStock:true})){
        setBrowsing(finish);
        controller.info(finish?'Projekt zakończony. Możesz wybrać kolejną płytkę.':'Nowa płytka. Ustaw zero X/Y przed pierwszym etapem.');
      }
    }});
  }
  useEffect(()=>{onPreparing?.(busy||Object.values(run?.stageStates||{}).some(value=>value.state==='running'));},[busy,run]);

  const savedRecovery=recovery&&<ProjectRecovery controller={controller} recovery={recovery} ask={ask} onMove={onMove}/>;
  const recoveryView=mobile&&recovery?<MobileDisclosure label="Przerwany etap" title="Wznowienie etapu" icon={IconPlayerPlay}
    value={`${recovery.finished} / ${recovery.total}`} alert visible={visible}>{savedRecovery}</MobileDisclosure>:savedRecovery;
  if(!source||browsing){
    const latest=new Map();for(const item of packages){const key=item.project.id;if(!latest.has(key))latest.set(key,item);}
    const projects=[...latest.values()];
    if(activeStage)projects.sort((a,b)=>Number(b.id===selected)-Number(a.id===selected));
    const projectList=items=><div class="project-list">{items.map(item=><button type="button" key={item.id}
      disabled={locked&&!(activeStage&&item.id===selected)} onClick={()=>chooseProject(item.id)}>
      <strong>{item.project.name}</strong><span>{activeStage&&item.id===selected?'Trwa etap · otwórz status':
        item.builtin?'Wbudowany projekt':`${item.project.side} · ${new Date(item.receivedAt).toLocaleDateString('pl-PL')}`}</span>
    </button>)}</div>;
    return <section class="pcb-projects"><div class="project-list-heading"><h2>{mobile?'Projekty':'Projekty PCB'}</h2><button type="button" aria-label="Odśwież projekty" disabled={locked} onClick={refreshSources}><IconRefresh size={18}/></button></div>
      {!mobile&&<p class="project-hint">Etapy PCB obejmują ścieżki, opcjonalne czyszczenie, otwory THT i obrys.</p>}
      {recoveryView}
      {projectList(mobile?projects.slice(0,3):projects)}
      {mobile&&projects.length>3&&<MobileDisclosure label="Wszystkie projekty" value={projects.length} icon={IconFolder} visible={visible}>{projectList(projects)}</MobileDisclosure>}
      {error&&<p role="alert">{error}</p>}
      {mobile?<MobileRow label="Plik NC" icon={IconFileImport} onClick={onManual} disabled={locked}/>:<button type="button" class="text-button manual-import" disabled={locked} onClick={onManual}><IconFileImport size={17}/>Import pojedynczego pliku NC</button>}
    </section>;
  }
  const cleaning=kind==='cleanup';
  const chosen=profile(cleaning?'isolation':kind);
  const baseReady=base?.state==='ready'&&!base.stale&&!base.report?.vOutline&&
    base.profile?.fingerprint===chosen?.fingerprint&&Object.entries(isolation).every(([k,v])=>base[k]===v);
  const capability=cleaning?{available:baseReady,reason:base?.report?.vOutline?
    'Wybierz osobny etap Obrys zamiast obrysu frezem V.':'Najpierw przygotuj aktualny podgląd Ścieżek.'}:capabilities[kind];
  const profileError=(!cleaning&&kind!=='isolation'&&toolStore?.error) || (!chosen?'Brak przygotowanego profilu dla tego etapu.':kind==='drilling'&&chosen.values?.drillOverrunMm===undefined?'Profil wiercenia wymaga aktualizacji przed użyciem.':'');
  const boardActions=[
    {label:'Zacznij od nowa',icon:IconRefresh,finish:false},
    {label:'Zakończ projekt',icon:IconDoorExit,finish:true},
  ];
  const xyStatus=recovery?.packageId===selected?'Zapisane odniesienie X/Y':run?.xyReady?'X/Y potwierdzone':'X/Y nieustawione';
  function openPreparation(field){
    if(mobile)setSetupPage(field);
    else document.getElementById(`project-setup-${field}`)?.focus();
  }
  const setupAttention=needsXY||needsStock;
  const setupValue=needsXY?'Ustaw X/Y':needsStock?'Podaj grubość':delivery==='sd'?'Karta SD':'X/Y ustawione';
  const setup=<section class="project-setup project-setup-inline" aria-label="Wspólne przygotowanie PCB">
      <div id="project-setup-stock" tabIndex={-1} class="project-stock-editor">{needsStock&&<span class="project-field-warning"><IconAlertCircleFilled size={17} aria-hidden="true"/>Wymagane do startu etapu</span>}<PcbNumber name="thicknessMm" prefix="project-stock" value={thickness} onChange={newStock} disabled={stockLocked} commitOnBlur/></div>
      {sdSupported&&<AppSelect id="project-delivery" label="Tryb pracy" value={delivery} disabled={locked}
        options={[{value:'stream',label:'Z RPi'},{value:'sd',label:'Karta SD (Wi-Fi)'}]} onChange={value=>update({delivery:value})}/>}
      <div id="project-setup-xy" tabIndex={-1} class="project-xy-inline"><span role="status" class={needsXY?'project-field-warning':undefined}>{needsXY&&<IconAlertCircleFilled size={17} aria-hidden="true"/>}{xyStatus}</span><button type="button" disabled={!controller.manualReady.value||busy||(recovery?.packageId===selected&&!recovery.reason?.includes("zero X/Y"))} title="Bieżące położenie zostanie zapisane jako X=0 i Y=0, bez ruchu osi." onClick={confirmXY}>Ustaw tutaj zero X/Y</button></div>
      <p class="project-datum-note">0,0: lewy dolny narożnik gotowej PCB · widok od strony frezowania · {source.project.side}{source.project.side==='B.Cu'?' (odbity)':''}</p>
    </section>;
  const throughControl=kind==='outline'&&chosen?.values?.retention==='through'&&<label class="cam-confirm"><input type="checkbox" checked={through} disabled={locked} onChange={e=>setThrough(e.currentTarget.checked)}/><span>Mocowanie utrzyma PCB po wycięciu na wylot.</span></label>;
  return <section class="pcb-project">
    {!mobile&&<button type="button" class="text-button project-back"
      disabled={locked} onClick={()=>chooseProject('')}><IconChevronLeft size={16}/>Projekty</button>}
    <div class="project-heading"><div><h2>{source.project.name}</h2><p>{source.project.side}{readyStock&&` · laminat ${Number(thickness).toLocaleString('pl-PL')} mm`} · wspólne zero X/Y</p></div>
      {mobile?<button type="button" class="project-options-button" aria-label="Opcje projektu" aria-haspopup="dialog"
        aria-expanded={projectOptions} onClick={()=>setProjectOptions(true)}>Opcje<IconDotsVertical size={17} aria-hidden="true"/></button>
        :<div class="project-lifecycle-actions">{boardActions.map(({label,icon:Icon,finish})=><button type="button" key={label}
          disabled={!!lifecycleBlocker} title={lifecycleBlocker||undefined} onClick={()=>changeBoard(finish)}><Icon size={17} aria-hidden="true"/>{label}</button>)}</div>}
    </div>
    {mobile&&<MobileSheet title="Opcje projektu" open={projectOptions&&visible} onClose={()=>setProjectOptions(false)}>
      {projectOptions&&<>{boardActions.map(({label,icon,finish})=><MobileRow key={label} label={label} icon={icon}
        disabled={!!lifecycleBlocker} onClick={()=>changeBoard(finish)}/>)}{lifecycleBlocker&&<p class="project-hint">{lifecycleBlocker}</p>}</>}
    </MobileSheet>}
    {recoveryView}
    {mobile?<><MobileRow label="Przygotowanie PCB" icon={setupAttention?IconAlertCircleFilled:IconFocus2} value={setupValue}
      alert={setupAttention} expanded={!!setupPage&&visible} onClick={()=>setSetupPage('overview')}/>
      <MobileSheet id="project-preparation" title="Przygotowanie PCB" open={!!setupPage&&visible}
        onClose={()=>setSetupPage(null)} pageKey={setupPage}
        initialSelector={setupPage&&setupPage!=='overview'?`#project-setup-${setupPage}`:undefined}>
        {setupPage&&visible&&setup}
      </MobileSheet></>:setup}
    <nav class="project-stage-tabs" aria-label="Etapy PCB" role="tablist">{projectStages.map(({id,label,icon:Icon},index)=><button type="button" id={`stage-${id}`} role="tab" tabIndex={kind===id?0:-1} aria-selected={kind===id} aria-controls="project-stage-panel" disabled={locked&&kind!==id} onClick={()=>setKind(id)} onKeyDown={event=>{if(controller.active.value)return;const target=event.key==='Home'?0:event.key==='End'?projectStages.length-1:event.key==='ArrowRight'?(index+1)%projectStages.length:event.key==='ArrowLeft'?(index+projectStages.length-1)%projectStages.length:null;if(target!==null){event.preventDefault();setKind(projectStages[target].id);document.getElementById(`stage-${projectStages[target].id}`)?.focus();}}}><Icon size={20}/><strong>{label}</strong>{!mobile&&<small>{id==='cleanup'&&!run?.stageStates?.cleanup?'Opcjonalnie':phaseText(run?.stageStates?.[id])}</small>}</button>)}</nav>
    <div id="project-stage-panel" role="tabpanel" aria-labelledby={`stage-${kind}`}>
      {cad.length!==1&&<p role="alert">Prześlij z Tractora jedną paczkę projektu PCB.</p>}
       <ProjectOperation key={`${setupId}-${kind}`} controller={controller} ask={ask} api={api} setupId={setupId} stageId={kind} stage={stage} busy={busy} xyReady={!!run?.xyReady} grid={grid} onGrid={update} edgeMidpoints={workspace?.edgeMidpoints||false} onEdgeMidpoints={value=>update({edgeMidpoints:value})} isolation={isolation} cleanup={cleanup} baseDone={baseReady&&base?.done} skipCleaning={()=>setKind(capabilities.drilling?.available?'drilling':'outline')} onIsolationOverlap={value=>update({overlap:value})} through={through} sourceGeometry={sourceGeometry} platedSlots={outlineSlots(cad[0]?.machining,source.project.side,sourceGeometry)} sourceError={sourceError} profile={chosen} thickness={thickness} capability={capability} profileError={profileError} prepare={()=>prepare(kind)} onProfile={id=>update({profileId:id})} profiles={available(kind)} onMove={onMove} mobile={mobile} visible={visible} throughControl={throughControl} delivery={delivery}
         onPreparation={openPreparation} onOpenProfiles={()=>onOpenProfiles(cleaning?'isolation':kind)} onProbeSettings={onProbeSettings}
         onReloadSource={()=>setSourceRevision(value=>value+1)}/>
      {error&&<p role="alert">{error}</p>}
    </div>
  </section>;
}
