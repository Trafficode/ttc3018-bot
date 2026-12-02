import {useEffect,useState} from 'preact/hooks';
import {IconPlayerPlay,IconPlayerPause,IconPlayerStop,IconCheck} from '@tabler/icons-preact';
import {AppSelect} from './AppSelect.jsx';
import {formatPassSettings,ParkedPass} from './Profiles.jsx';
import {ToolpathPreview} from './CamPanel.jsx';
import {createSurfacePlan,defaultSurfaceSettings} from './surface-plan.js';
import {projectReadiness,firstProbePlan,projectProbeFailure} from './project-readiness.js';
import {probeDistanceLimit,probeNumber,probeSettings} from './probe-settings.js';
import {projectProbeReadings} from './probe-readings.js';
import {formatMillingTime,millingSeconds} from './milling-time.js';

const titles={isolation:'Ścieżki',drilling:'Otwory THT',outline:'Obrys'};
const isolationChoices=[
  {value:'0',label:'1 przejazd'},
  {value:'50',label:'2 przejazdy · zakładka 50%'},
  {value:'75',label:'2 przejazdy · zakładka 75%'},
];
export function ProjectOperation({controller,ask,api,setupId,stageId,stage,busy,xyReady,grid,onGrid,through,sourceGeometry,sourceError,profile,thickness,capability,profileError,prepare,onProfile,profiles=[],onMove,isolation,onIsolationOverlap}){
  const [geometry,setGeometry]=useState(null),[error,setError]=useState(''),[acceptedReview,setAcceptedReview]=useState('');
  const [verifiedRecovery,setVerifiedRecovery]=useState('');
  const [edgeMidpoints,setEdgeMidpoints]=useState(false);
  const cnc=controller.cnc.value,job=cnc.job||{},cycle=cnc.project_cycle;
  const current=cycle?.setupId===setupId&&cycle?.stage===stageId?cycle:null;
  const running=current?.active;
  const {isolationPasses,isolationOverlapPercent}=isolation;
  const stagePasses=stage?.isolationPasses??1;
  const stageOverlap=stage?.isolationOverlapPercent??(stagePasses===2?50:0);
  const settingsMatch=!stage||stageId!=='isolation'||(
    stagePasses===isolationPasses&&stageOverlap===isolationOverlapPercent);
  const currentStage=settingsMatch&&!stage?.stale?stage:null;
  const candidate=cnc.project_recovery;
  const recovery=candidate&&stageId==='isolation'&&candidate.setupId===setupId&&
    candidate.camId===currentStage?.camId&&currentStage?.profile?.fingerprint===profile?.fingerprint?candidate:null;
  const recoveryKey=recovery?`${recovery.id}:${recovery.track}`:'';
  useEffect(()=>setVerifiedRecovery(''),[recoveryKey,cnc.connected,running]);
  const loaded=currentStage?.loaded&&job.pcb_flow?.id===currentStage.camId;
  const toolWidth=profile?.model&&Number.isFinite(profile.depth)?profile.model.intercept_mm+profile.model.slope*profile.depth:null;
  const stepover=isolationPasses===2?toolWidth*(100-isolationOverlapPercent)/100:0;
  const nominalWidth=toolWidth+stepover;
  const outlineFeed=stageId==='isolation'?profile?.outline_feed:null;
  const depthPasses=stageId==='isolation'?(profile?.depth_passes??1):1;
  const visual=(currentStage?geometry:null)||sourceGeometry,box=visual?.bounds;
  const mechanical=stageId!=='isolation';
  const extraPoints=stageId==='outline'&&edgeMidpoints;
  const diameter=stageId==='outline'?Number(profile?.values?.millDiameterMm||1):0;
  const margin=mechanical?Math.max(1,diameter/2+.25):0;
  const sourceBounds=box?{X:[box[0],box[2]],Y:[box[1],box[3]]}:null;
  const bounds=mechanical?sourceBounds:loaded?job.bounds_mm:currentStage?.operation?.boundsMm||currentStage?.report?.boundsMm||sourceBounds;
  const area=box&&mechanical?{X:[box[0]-margin,box[2]+margin],Y:[box[1]-margin,box[3]+margin]}:bounds;
  const samples=extraPoints?3:2;
  const plan=bounds&&area?createSurfacePlan(bounds,{...defaultSurfaceSettings(bounds),area,...(mechanical?{columns:samples,rows:samples}:grid),perimeterOnly:extraPoints}):null;
  const points=projectProbeReadings(plan?.points||[],cnc,setupId,stageId);
  useEffect(()=>{let alive=true;setGeometry(null);if(stage?.camId&&['ready','blocked'].includes(stage.state))api(`/api/cam/preview/${stage.camId}`).then(r=>r.json()).then(v=>{if(alive)setGeometry(v);}).catch(()=>{});return()=>{alive=false;};},[stage?.camId,stage?.state]);
  const readyStock=Number.isFinite(Number(thickness))&&Number(thickness)>=.3&&Number(thickness)<=3;
  const limits=probeSettings(cnc);
  const lastPoint=plan?.points?.at(-1);
  const millingTime=currentStage?.state==='ready'&&stageId==='isolation'&&
    currentStage.profile?.fingerprint===profile?.fingerprint
    ?formatMillingTime(millingSeconds(currentStage.report?.millingMotion,limits,cnc.info,
      {startXY:lastPoint?[lastPoint.x,lastPoint.y]:undefined})):null;
  const referenceDistance=probeDistanceLimit(cnc);
  const gridDistance=probeDistanceLimit(cnc,1.4);
  const firstProbe=firstProbePlan(cnc,referenceDistance,limits.z_feed_mm_min);
  const probeFailure=projectProbeFailure(cnc,setupId);
  const blocked=currentStage?.state==='blocked'&&currentStage.profile?.fingerprint===profile?.fingerprint;
  const review=stageId==='isolation'&&currentStage?.profile?.fingerprint===profile?.fingerprint?currentStage?.report?.padTrimReview:null;
  const reviewKey=review?.requiresAcceptance?`${stage.camId}:${review.id}`:'';
  const previewMatches=!!geometry&&geometry.padTrimReviewId===review?.id;
  const reviewAccepted=!!reviewKey&&acceptedReview===reviewKey;
  useEffect(()=>setAcceptedReview(''),[stage?.camId,profile?.fingerprint,setupId,thickness,isolationOverlapPercent]);
  const readiness=projectReadiness({cnc,known:controller.known.value,pending:controller.pending.value,active:controller.active.value,busy,xyReady,bounds,thickness,profile,profileError,capability,done:stage?.done&&settingsMatch,blocked,geometryError:currentStage?.error||currentStage?.report?.checks?.findings?.[0]?.message,reviewRequired:!!reviewKey,reviewAccepted,previewMatches,stageId,referenceDistance,referenceFeed:limits.z_feed_mm_min});
  const canMeasure=readiness.measure.length===0,canExecute=readiness.execute.length===0;
  function execute(measureOnly=false){
    if(measureOnly?!canMeasure:!canExecute)return;
    const body={setupId,stage:stageId,...(!measureOnly&&stageId==='isolation'?isolation:{}),thicknessMm:Number(thickness),profileId:profile?.id,fingerprint:profile?.fingerprint,acceptedPadTrim:!measureOnly&&reviewAccepted?{camId:stage.camId,reviewId:review.id}:undefined,confirmedThroughCut:through,confirmed:true,fixed_probe:true,columns:grid.columns,rows:grid.rows,edgeMidpoints:extraPoints,distance:referenceDistance,position:[...cnc.position],probe_settings_revision:limits.revision};
    const count=mechanical?(extraPoints?8:4):grid.columns*grid.rows;
    const autoResume=!measureOnly&&stageId==='isolation'&&cnc.transport==='wifi'&&limits.tcp_auto_resume;
    const description=`${!measureOnly&&reviewKey?`AKCEPTACJA ZWĘŻENIA PADÓW: ${review.removedAreaMm2.toFixed(3)} mm² projektowanej miedzi zostanie usunięte w czerwonych obszarach podglądu. Zmianie ulegną pady i ścieżki; parametry elektryczne oraz lutowalność mogą się zmienić.\n\n`:''}${titles[stageId]}${!measureOnly&&stageId==='isolation'?` · ${isolationPasses} przejazd${isolationPasses===2?`y · zakładka ${isolationOverlapPercent}%`:''}${toolWidth?` · pas ${isolationPasses===2?'do ':''}${nominalWidth.toFixed(3)} mm`:''}`:''}${outlineFeed&&!measureOnly?` · obrys frezem V ${probeNumber(outlineFeed)} mm/min`:''}${depthPasses>1?` · ${depthPasses} przejścia w głąb`:''}${profile?` · ${profile.name}`:''}${measureOnly?'':` · laminat ${thickness} mm`}.\n\n${measureOnly?'Pomiar Z bez frezowania i bez wymagania gotowego CAM.':'Potwierdzasz zamontowane narzędzie i mocowanie. Panel przygotuje i sprawdzi przejazdy, zmierzy Z, a następnie automatycznie uruchomi wrzeciono i obróbkę. Jeśli nowy wynik wymaga zwężenia padów, przed ruchem pokaże podgląd do osobnej akceptacji.'}\nPomiar: punkt odniesienia i ${count} punktów${mechanical?' na nieobrobionej ramie miedzi':''}. Pierwszy pomiar pod bieżącym X=${cnc.position[0].toFixed(3)}, Y=${cnc.position[1].toFixed(3)}. Zjazd do styku: maks. ${probeNumber(referenceDistance)} mm${firstProbe?`, od Z=${firstProbe.start[2].toFixed(3)} do Z=${firstProbe.targetZ.toFixed(3)} mm`:''}. Posuw sondowania Z: ${limits.z_feed_mm_min} mm/min. Zjazdy w punktach: maks. ${probeNumber(gridDistance)} mm. Przejazdy XY: ${limits.xy_feed_mm_min} mm/min · wysokość ${probeNumber(limits.travel_clearance_mm)} mm. Sprawdź prześwit nad mocowaniami. Wyłącz wrzeciono przed pomiarem i ustaw narzędzie blisko nad miedzią. Sprawdź całe pole pomiaru i przewód sondy na obudowie wrzeciona. Pozostań przy wyłączniku.${stageId==='outline'&&!measureOnly?' Dla otworów montażowych użyj frezu skrawającego czołem.':''}${stageId==='drilling'?' Każda kolejna średnica wymaga wymiany wiertła i osobnego uruchomienia.':''}`;
    const scheduled=!measureOnly&&stageId==='isolation'?[
      ...(profile?.cut_passes||[]).map((row,i)=>`Ścieżki ${i+1} · ${formatPassSettings(row)}`),
      ...(profile?.outline_passes||[]).map((row,i)=>`Obrys ${i+1} · ${formatPassSettings(row)}`),
    ]:[];
    const hasPark=stageId==='isolation'&&!measureOnly&&
      [...(profile?.cut_passes||[]),...(profile?.outline_passes||[])].some(row=>row.stop_before);
    ask(measureOnly?'project_measure':'project_execute',{description:description+(scheduled.length?`\n\n${scheduled.join('\n')}`:'')+
      (hasPark?'\nPostój wymaga odczytu Z w zerze X/Y. Jeśli zero leży poza siatką, wykonaj tam pierwszy pomiar na miedzi.':'')+
      (!measureOnly&&millingTime?`\nSzacowany czas frezowania: ${millingTime}.`:'')+(autoResume?
      '\nPo utracie TCP panel może ponownie uruchomić wrzeciono i wznowić od potwierdzonego punktu. Pozostań przy maszynie.':''),
      execute:async()=>{setError('');try{return await(await api(`/api/pcb-projects/${measureOnly?'measure':'execute'}`,{method:'POST',body:JSON.stringify(body)})).json();}catch(cause){setError(cause.message);throw cause;}}});
  }
  const problem=current?.phase==='failed'&&!probeFailure?current.error:currentStage?.error||currentStage?.report?.checks?.findings?.[0]?.message;
  const phase=running?current.phase:stage?.done&&settingsMatch?'completed':current?.phase==='measured'?'measured':currentStage?.state==='running'?'preparing':'ready';
  const text={preparing:'Przygotowanie przejazdów',loading:'Przygotowanie narzędzia',probing:cnc.z_probe?.attempt?.phase==='reference'?(stageId==='drilling'?'Szukanie zera Z':'Szukanie powierzchni Z przed mapą'):`Pomiar Z · ${cnc.z_probe?.completed||0}/${cnc.z_probe?.total||1}`,cutting:job.state==='paused'?'Obróbka wstrzymana':'Trwa obróbka',completed:'Etap wykonany',measured:'Pomiar Z zakończony · bez obróbki',ready:reviewKey&&!reviewAccepted?'Sprawdź zwężenie padów':blocked?'Geometria zablokowana':canExecute?'Gotowe do uruchomienia':'Przygotowanie stanowiska'}[phase]||'Etap zatrzymany';
  return <section class="project-operation stage-workspace" aria-label="Przygotowanie i wykonanie etapu">
    <div class="operation-layout"><div class="operation-visual">
      {visual?<ToolpathPreview geometry={stageId==='outline'&&sourceGeometry?.mountingHoles?.length?{...visual,holes:sourceGeometry.mountingHoles}:visual} probePoints={points} findings={currentStage?.report?.checks?.findings||[]} recoveryPoint={recovery?.point} showDatum probeReadingsHistorical={!cnc.surface_map?.valid&&!cnc.surface_map?.active} compactLabel={`${titles[stageId]} · ${box[2]-box[0]} × ${box[3]-box[1]} mm · ${points.length} punktów Z + odniesienie${geometry&&currentStage?' · przejazdy CAM':' · layout PCB'}`}/>:<p class="preview-placeholder">{sourceError||'Wczytywanie layoutu PCB…'}</p>}
    {probeFailure&&<details class="probe-recovery" open><summary>Poprzedni pomiar Z: brak styku{probeFailure.code==='ALARM:5'?' (ALARM:5)':''}</summary><p>{probeFailure.reference?'Przerwano pomiar odniesienia Z. Frezowanie nie rozpoczęło się.':'Przerwano pomiar siatki. Mapa Z nie jest ważna.'}</p>{probeFailure.attempt&&<p class="probe-travel">Tamta próba: X={probeFailure.attempt.start[0].toFixed(3)}, Y={probeFailure.attempt.start[1].toFixed(3)} · Z {probeFailure.attempt.start[2].toFixed(3)} → {probeFailure.attempt.targetZ.toFixed(3)} mm · maks. {probeFailure.attempt.distanceMm.toFixed(2)} mm.</p>}<p>Ustaw frez nad ciągłą miedzią, blisko powierzchni, i sprawdź obwód sondy. Odległość od miedzi musi być mniejsza niż dozwolony zjazd. Odczyt Z sam nie mierzy tej odległości.</p>{onMove&&<button type="button" class="text-button" disabled={controller.active.value||!!controller.pending.value} onClick={onMove}>Ustaw wysokość w Ruchu</button>}</details>}
    </div><div class="operation-controls">
      <div class="stage-tool-heading"><h3>{titles[stageId]}</h3><span class="stage-status" role="status">{text}</span></div>
      {stageId==='isolation'&&<p class="project-hint">{millingTime
        ?<><strong>Szacowany czas frezowania: {millingTime}</strong> · bez sondowania Z i oczekiwania</>
        :'Czas frezowania pojawi się po przygotowaniu podglądu CAM.'}</p>}
      {outlineFeed&&<p class="project-hint">Płytki obrys frezem V · {probeNumber(outlineFeed)} mm/min</p>}
      {depthPasses>1&&<p class="project-hint">{depthPasses} przejścia w głąb · do {probeNumber(profile.depth)} mm</p>}
      {profiles.length>1?<AppSelect id={`project-profile-${stageId}`} label="Narzędzie" value={profile?.id||''} disabled={controller.active.value||busy} onChange={onProfile} options={profiles.map(p=>({value:p.id,label:p.name}))}/>:<p class="project-tool">Narzędzie: <strong>{profile?.name||'Brak profilu'}</strong></p>}
      {!running&&!(stage?.done&&settingsMatch)&&(canExecute||readiness.execute.some(item=>item.id!=='consent'))&&<div id="project-execution-readiness" class={`execution-readiness ${canExecute?'ready':''}`} role="status" aria-live="polite"><strong>{canExecute?'Gotowe do pomiaru Z i obróbki':'Przed startem wykonaj:'}</strong>{!canExecute&&<ul>{readiness.execute.map(item=><li key={item.id}>{item.text}</li>)}</ul>}{!canExecute&&canMeasure&&<small>Sam „Tylko pomiar Z” jest dostępny.</small>}</div>}
      {stage?.operation&&stageId!=='isolation'&&<p class="project-hint">{stage.operation.title}{stageId==='drilling'?` · wiertło ${(stage.index||0)+1}/${stage.total}`:''}</p>}
      {!running&&<details class="project-reference"><summary>Pierwszy pomiar Z · maks. {probeNumber(referenceDistance)} mm</summary><p>Najpierw styk pod bieżącym X/Y, potem mapa. Przy wymianie narzędzia ustaw je nad tym samym punktem na nienaruszonej miedzi. Ustaw frez blisko nad ciągłą miedzią, przy wyłączonym wrzecionie.</p>{firstProbe&&<p class="probe-travel">X={firstProbe.start[0].toFixed(3)}, Y={firstProbe.start[1].toFixed(3)} · Z {firstProbe.start[2].toFixed(3)} → {firstProbe.targetZ.toFixed(3)} mm · F{firstProbe.feedMmMin}.</p>}<p>To zakres współrzędnych sterownika, a nie zmierzona wysokość nad miedzią. Limit zjazdu nie jest głębokością frezowania.</p>{onMove&&<button type="button" class="text-button" disabled={controller.active.value||!!controller.pending.value} onClick={onMove}>Przejdź do Ruchu</button>}</details>}
      {stageId==='isolation'&&<div class="isolation-pass-settings"><AppSelect id="project-isolation-passes" label="Szerokość izolacji" value={String(isolationOverlapPercent)} disabled={controller.active.value||busy} onChange={v=>onIsolationOverlap(Number(v))} options={isolationChoices}/><p class="project-hint">{toolWidth?`Frez ${toolWidth.toFixed(3)} → pas ${isolationPasses===2?'do ':''}${nominalWidth.toFixed(3)} mm${isolationPasses===2?` · krok ${stepover.toFixed(3)} mm`:''}. `:''}{isolationPasses===2?'Drugi tor tylko na zewnątrz. W ciasnych miejscach poszerzenie jest ograniczone.':'Czerwone obszary pokazują ubytek miedzi.'}{!settingsMatch&&' Zmieniono szerokość — przygotuj nowy podgląd.'}</p></div>}
      {stageId==='isolation'?<div class="project-grid-settings"><div class="grid-counts">{[['columns','Punkty X'],['rows','Punkty Y']].map(([key,label])=><AppSelect id={`project-grid-${key}`} label={label} value={String(grid[key])} disabled={controller.active.value||busy} options={Array.from({length:9},(_,i)=>({value:String(i+3),label:String(i+3)}))} onChange={v=>onGrid({...grid,[key]:Number(v)})}/>)}</div><small>{grid.columns*grid.rows} punktów{plan&&!plan.error?` · rozstaw ${plan.spacingX.toFixed(1)} × ${plan.spacingY.toFixed(1)} mm`:''}</small></div>:<><p class="project-hint">{extraPoints?'8':'4'} punkty na ramie miedzi + odniesienie.</p>{stageId==='outline'&&<label class="profile-confirm-measurement"><input type="checkbox" checked={edgeMidpoints} disabled={controller.active.value||busy} onChange={event=>setEdgeMidpoints(event.currentTarget.checked)}/>Zmierz też środki krawędzi</label>}</>}
      {reviewKey&&!running&&<div id={!canExecute&&readiness.execute.every(item=>item.id==='consent')?'project-execution-readiness':undefined} class="pad-trim-review" role="region" aria-label="Akceptacja zwężenia padów"><strong>Frez wejdzie w ciasne szczeliny</strong><p>Czerwone pola: usuwana część padów i ścieżek · {review.removedAreaMm2.toFixed(3)} mm². Podgląd pokazuje przewidywany wynik dla tego profilu.</p><label><input type="checkbox" checked={reviewAccepted} disabled={!previewMatches||controller.active.value||busy} onChange={e=>setAcceptedReview(e.currentTarget.checked?reviewKey:'')}/><span>Akceptuję zwężenie padów i ścieżek pokazane na czerwono.</span></label></div>}
      {stage?.done&&settingsMatch?<p class="project-success"><IconCheck size={18}/>Etap wykonany</p>:running?<div class="stage-actions"><button type="button" class="stop" onClick={()=>controller.send({action:'project_cycle_stop'},true)}><IconPlayerStop size={18}/>Stop etapu</button>{phase==='cutting'&&!job.parked_pass&&<button type="button" disabled={!cnc.fresh} onClick={()=>job.state==='paused'?ask('job_resume'):controller.send({action:'job_pause',job_id:job.id},true)}>{job.state==='paused'?<IconPlayerPlay size={17}/>:<IconPlayerPause size={17}/>}{job.state==='paused'?'Wznów':'Pauza'}</button>}</div>:<button type="button" class="primary project-primary" aria-describedby="project-execution-readiness" title={readiness.execute.map(item=>item.text).join('\n')||'Rozpocznij pomiar Z i obróbkę'} disabled={!canExecute} onClick={()=>execute()}><IconPlayerPlay size={18}/>Wykonaj etap</button>}
      {running&&<ParkedPass controller={controller} job={job}/>}
      {recovery&&<div class="execution-readiness" role="region" aria-label="Wznowienie frezowania">
        <strong>Wznowienie · tor {recovery.track} z {recovery.total}</strong>
        <p>Niebieski znacznik pokazuje początek toru. {recovery.reason||'Przejazd użyje zapisanej mapy Z.'}</p>
        {recovery.requiresReference&&!recovery.reason&&<label class="profile-confirm-measurement">
          <input type="checkbox" checked={verifiedRecovery===recoveryKey} onChange={e=>setVerifiedRecovery(e.currentTarget.checked?recoveryKey:'')}/>
          Sprawdziłem fizycznie zero X/Y i odniesienie Z na nienaruszonej miedzi{recovery.referenceXY&&
            ` przy X ${probeNumber(recovery.referenceXY[0])}, Y ${probeNumber(recovery.referenceXY[1])} mm`}.
        </label>}
        <button type="button" disabled={!!recovery.reason||!controller.manualReady.value||busy||
          (recovery.requiresReference&&verifiedRecovery!==recoveryKey)}
          onClick={()=>ask('project_recover',{recovery_id:recovery.id,track:recovery.track,reference_verified:verifiedRecovery===recoveryKey})}>
          Wznów od toru {recovery.track}
        </button>
      </div>}
      {running&&<progress max={phase==='probing'?cnc.z_probe?.total||1:job.total||1} value={phase==='probing'?cnc.z_probe?.completed||0:job.acknowledged||0} aria-label="Postęp etapu"/>}
      {!running&&<div class="stage-secondary"><button type="button" class="text-button" disabled={!canMeasure} title={readiness.measure.map(item=>item.text).join('\n')||'Pomiar Z bez frezowania'} onClick={()=>execute(true)}>Tylko pomiar Z</button>{(problem||!settingsMatch||stage?.stale||!stage||stage.profile?.fingerprint!==profile?.fingerprint)&&<button type="button" class="text-button" disabled={controller.active.value||busy||!readyStock||!profile||!capability?.available||!!profileError} onClick={prepare}>{problem||!settingsMatch||stage?.stale?'Ponów przygotowanie':'Przygotuj podgląd'}</button>}</div>}
      {stage?.stale&&!running&&<p class="project-hint" role="status">Program nieaktualny — wybierz „Ponów przygotowanie”.</p>}
      {(problem||error)&&<p class="stage-error" role="alert">{error||problem}</p>}
      {through&&<p class="project-hint">Cięcie na wylot · mocowanie potwierdzone.</p>}
    </div></div>
  </section>;
}
