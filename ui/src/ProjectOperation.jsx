import {useEffect,useState} from 'preact/hooks';
import {IconAlertCircleFilled,IconPlayerPlay,IconPlayerPause,IconPlayerStop,IconCheck,IconFocus2,IconZoomIn} from '@tabler/icons-preact';
import {formatPassSettings,formatPassTravel,ParkedPass,profileCutPasses} from './Profiles.jsx';
import {ProbeDeltaReadings,ToolpathPreview} from './CamPanel.jsx';
import {stagePreview} from './outline-preview.js';
import {projectProbeOptions} from './project-setup.js';
import {createSurfacePlan,defaultSurfaceSettings} from './surface-plan.js';
import {projectReadiness,projectReadinessItems,sdStartReadiness,firstProbePlan,projectProbeFailure} from './project-readiness.js';
import {mapReach,probeDistanceLimit,probeNumber,probeSettings} from './probe-settings.js';
import {projectProbeReadings} from './probe-readings.js';
import {parkAction,parkHint} from './sd-park-recovery.js';
import {millingSeconds,stageEstimate} from './milling-time.js';
import {mechanicalSummary} from './mechanical-motion.js';
import {MobileDisclosure,MobileSheet} from './MobileSheet.jsx';
import {FieldHelp} from './FieldHelp.jsx';
import {StageReadiness,StageReadinessList} from './StageReadiness.jsx';

import {BoardDrawing,useEstimate} from './ProjectLibrary.jsx';
const titles={isolation:'Ścieżki',drilling:'Otwory THT',outline:'Obrys'};

const sdPhases={
  parking:'Powrót do 0,0 · Z +2 mm', ready:'Pomiar Z gotowy', waiting:'Oczekuje na kolejny przejazd',
  reconnecting:'Sprawdzanie gotowości do startu SD',
  between:'Przygotowanie pliku SD', uploading:'Wgrywanie pliku na SD', upload_failed:'Błąd wgrywania',
  running:'Sterownik wykonuje plik SD', review:'Wynik przejazdu niepotwierdzony',
  stopping:'Zatrzymywanie pliku', stopping_reset:'Potwierdzanie zatrzymania',
  stop_unconfirmed:'Zatrzymanie niepotwierdzone',
};
function PreparationPlot({geometry,slots,side,error,onRetry,onPreview,mechanical}){
  const [x,y,right,top]=geometry?.bounds||[];
  const w=right-x,h=top-y;
  return <figure class="board-plot" aria-label="Podgląd PCB · zero X/Y w lewym dolnym narożniku">
    <figcaption><span>{side}</span>
      {geometry&&<span>{probeNumber(w)} × {probeNumber(h)} mm</span>}
    </figcaption>
    {geometry&&<button type="button" class="prep-zoom" onClick={onPreview} aria-haspopup="dialog"
      aria-label={mechanical?'Powiększ podgląd PCB i pokaż punkt Z':'Powiększ podgląd PCB i pokaż punkty Z'}
      title={mechanical?'Podgląd PCB i punkt Z':'Podgląd PCB i punkty Z'}>
      <IconZoomIn size={20} aria-hidden="true"/>
    </button>}
    {geometry?<div class="prep-board" style={{'--ratio':w/h}}>
      <BoardDrawing geometry={geometry} slots={slots}/>
      <span class="prep-datum" aria-hidden="true">0,0</span>
    </div>:<div class="board-message" role="status">{error||'Wczytywanie płytki…'}
      {error&&<button type="button" onClick={onRetry}>Wczytaj ponownie</button>}
    </div>}
  </figure>;
}

export function ProjectOperation({controller,ask,api,setupId,stageId,stage,busy,xyReady,grid,baseGrid,through,platedSlots=[],sourceGeometry,sourceError,profile,thickness,capability,profileError,prepare,onChooseProfile,onMove,isolation,setup,page,setPage,customStock,workspace,side,mobile=false,visible=true,throughControl,onProbeSettings,onReloadSource}){
  const [geometry,setGeometry]=useState(null),[error,setError]=useState(''),[acceptedReview,setAcceptedReview]=useState('');
  const [previewError,setPreviewError]=useState(false),[previewRevision,setPreviewRevision]=useState(0);
  const cnc=controller.cnc.value,job=cnc.job||{},cycle=cnc.project_cycle;
  const sameStage=kind=>kind===stageId||(kind==='cleanup'&&stageId==='isolation');
  const current=cycle?.setupId===setupId&&sameStage(cycle?.stage)?cycle:null;
  const running=current?.active;
  const sd=cnc.project_sd?.id===current?.id?cnc.project_sd:null;
  const sdActive=!!sd?.active;
  const park=parkAction(sd);
  const parkMessage=parkHint(sd);
  const {isolationPasses,isolationOverlapPercent}=isolation;
  const stagePasses=stage?.isolationPasses??1;
  const stageOverlap=stage?.isolationOverlapPercent??(stagePasses===2?50:0);
  const mechanical=stageId==='drilling'||stageId==='outline';
  const settingsMatch=!stage||mechanical||(
    stagePasses===isolationPasses&&stageOverlap===isolationOverlapPercent&&
    (stage.overcutMm??0)===(isolation.overcutMm??0));
  const currentStage=settingsMatch&&!stage?.stale?stage:null;
  const candidate=cnc.project_recovery;
  const recovery=candidate&&sameStage(candidate.stage)&&candidate.setupId===setupId?candidate:null;
  const toolWidth=profile?.model&&Number.isFinite(profile.depth)?profile.model.intercept_mm+profile.model.slope*profile.depth:null;
  const stepover=isolationPasses===2?toolWidth*(100-isolationOverlapPercent)/100:0;
  const nominalWidth=toolWidth+stepover;
  const outlineFeed=stageId==='isolation'?profile?.outline_feed:null;
  const depthPasses=stageId==='isolation'?(profile?.depth_passes??1):1;
  const visual=(currentStage?geometry:null)||sourceGeometry,box=visual?.bounds;

  const bounds=box?{X:[0,box[2]-box[0]],Y:[0,box[3]-box[1]]}:null;
  const margin=1.75;
  const area=bounds?{X:[-margin,bounds.X[1]+margin],Y:[-margin,bounds.Y[1]+margin]}:null;
  const plan=!mechanical&&bounds?createSurfacePlan(bounds,{...defaultSurfaceSettings(bounds),area,...grid}):null;
  const surface=cnc.surface_map;
  const usingMap=!!(running&&current.reusedMapId&&current.reusedMapId===surface?.id);
  const points=mechanical?[{x:-1,y:-1,number:1}]:usingMap?surface.samples:projectProbeReadings(plan?.points||[],cnc,setupId,stageId,false);
  const historical=!cnc.surface_map?.valid&&!cnc.surface_map?.active;
  useEffect(()=>{
    let alive=true;
    setGeometry(null);setPreviewError(false);
    if(stage?.camId&&['ready','blocked'].includes(stage.state)){
      api(`/api/cam/preview/${stage.camId}`).then(r=>r.json()).then(v=>{if(alive)setGeometry(v);})
        .catch(()=>{if(alive)setPreviewError(true);});
    }
    return()=>{alive=false;};
  },[stage?.camId,stage?.state,previewRevision]);
  const readyStock=Number.isFinite(Number(thickness))&&Number(thickness)>=.3&&Number(thickness)<=3;
  const limits=probeSettings(cnc);
  const liveSd=cnc.connected&&cnc.fresh&&cnc.transport==='wifi';
  const motion=mechanical?currentStage?.operation?.millingMotion:currentStage?.report?.millingMotion;
  const toolValues=mechanical?profile?.values:null;
  const startXY=[0,0];
  const previewSeconds=currentStage?.state==='ready'&&!currentStage.done&&currentStage.profile?.fingerprint===profile?.fingerprint
    ?millingSeconds(motion,limits,cnc.info,{startXY,isolation:stageId==='isolation',toolValues}):null;
  const {total:millingTime,remaining}=stageEstimate({sd,live:liveSd,previewSeconds});
  const referenceDistance=probeDistanceLimit(cnc);
  const reach=mapReach(limits.map_clearance_mm);
  const probeFailure=current&&projectProbeFailure(cnc,setupId);
  const blocked=currentStage?.state==='blocked'&&currentStage.profile?.fingerprint===profile?.fingerprint;
  const review=stageId==='isolation'&&currentStage?.profile?.fingerprint===profile?.fingerprint?currentStage?.report?.padTrimReview:null;
  const reviewKey=review?.requiresAcceptance?`${stage.camId}:${review.id}`:'';
  const previewMatches=!!geometry&&geometry.padTrimReviewId===review?.id;
  const reviewAccepted=!!reviewKey&&acceptedReview===reviewKey;
  useEffect(()=>setAcceptedReview(''),[stage?.camId,profile?.fingerprint,setupId,thickness,isolationOverlapPercent]);
  const toolReference=xyReady?[-1,-1]:null;
  const toolPark=cnc.project_datum?.setupId===setupId?cnc.project_datum?.toolChange:null;
  const needsToolLower=!!toolPark&&Array.isArray(cnc.position)&&cnc.position[2]>toolPark.position[2]-toolPark.dropMm+.01;
  const lowerAtStart=needsToolLower&&cnc.position.every((value,index)=>Math.abs(value-toolPark.position[index])<=.01);
  const probePosition=lowerAtStart?[...cnc.position.slice(0,2),cnc.position[2]-toolPark.dropMm]:cnc.position;
  const firstProbe=firstProbePlan({...cnc,position:probePosition},referenceDistance,limits.z_feed_mm_min);
  const mountingRequired=!!throughControl&&!through;
  const readiness=projectReadiness({cnc,known:controller.known.value,pending:controller.pending.value,active:controller.active.value,busy,xyReady,bounds,thickness,profile,profileError,capability,done:stage?.done&&settingsMatch,blocked,geometryError:currentStage?.error||currentStage?.report?.checks?.findings?.[0]?.message,reviewRequired:!!reviewKey,reviewAccepted,previewMatches,previewError,stageId,referenceDistance,referenceFeed:limits.z_feed_mm_min,toolReference,baseGrid,mountingRequired});
  if(!cnc.preview&&cnc.transport!=='wifi')readiness.execute.push({id:'sd-wifi',text:cnc.connected?
    'Rozłącz USB przyciskiem w górnym pasku. Po ponownym otwarciu okna połączenia wybierz Wi-Fi.':
    'Do pracy z kartą SD wybierz Wi-Fi w oknie połączenia.'});
  if(outlineFeed)readiness.execute.push({id:'sd-outline',text:'Wybierz profil ścieżek bez płytkiego obrysu frezem V. Obrys wykonasz osobno.'});
  if(needsToolLower&&!lowerAtStart){
    const reason={id:'tool-reference',text:'Wróć do pozycji wymiany narzędzia lub ustaw Z ręcznie przed pomiarem.'};
    readiness.measure.push(reason);readiness.execute.push(reason);
  }
  const estimated=useEstimate({controller,workspace,profile:()=>profile,capabilities:{[stageId]:capability},
    enabled:visible&&!!sourceGeometry&&!millingTime&&!running&&!candidate&&!stage?.done&&
      controller.known.value&&!controller.active.value&&!controller.data.value?.cam_preparing},stageId);
  const canMeasure=!mechanical&&readiness.measure.length===0,canExecute=readiness.execute.length===0;
  const canStartSd=sdActive&&['ready','waiting','upload_failed'].includes(sd.phase);
  const sdStartReasons=canStartSd?sdStartReadiness(cnc,controller.pending.value):[];
  const showPreflight=!candidate&&!running&&!(stage?.done&&settingsMatch);
  const items=projectReadinessItems(canStartSd?sdStartReasons:showPreflight?readiness.execute:[],
    canStartSd?[]:readiness.measure,{cnc,known:controller.known.value,active:controller.active.value,sourceError,sdStart:canStartSd});
  const hasDiagnostic=!mechanical&&!candidate&&!running;
  const stepFor=(...targets)=>items.find(item=>targets.includes(item.target));
  function focusField(id,open=false){
    requestAnimationFrame(()=>{
      const field=document.getElementById(id);
      field?.focus();
      if(open&&field instanceof HTMLButtonElement)field.click();
    });
  }
  function openRequirement({target}){
    if(target==='xy'||target==='stock'){
      setPage(null);focusField(`project-setup-${target}`);
    }else if(target==='connect'){
      setPage(null);
      focusField('connect-cnc',!cnc.connected);
    }else if(target==='settings'){
      setPage(null);onProbeSettings();
    }else if(target==='machine'){
      setPage(null);focusField('cnc-badge',true);
    }else if(target==='mounting'){
      setPage(null);focusField('stage-field-mounting');
    }else if(target==='tool'){
      setPage(null);onChooseProfile();
    }else{
      const id=target==='probe'||target==='tool-reference'?'probe':'geometry';
      setPage({id,target,back:page?.id==='requirements'});
    }
  }
  const cutPasses=stageId==='isolation'&&profile?profileCutPasses(profile):[];
  function execute(measureOnly=false){
    if(measureOnly?!canMeasure:!canExecute)return;
    const body={setupId,stage:stageId,...projectProbeOptions(stageId,measureOnly,grid,baseGrid),...(!measureOnly&&!mechanical?isolation:{}),thicknessMm:Number(thickness),profileId:profile?.id,fingerprint:profile?.fingerprint,acceptedPadTrim:!measureOnly&&reviewAccepted?{camId:stage.camId,reviewId:review.id}:undefined,confirmedThroughCut:through,confirmed:true,fixed_probe:true,distance:referenceDistance,position:[...cnc.position],probe_settings_revision:limits.revision};
    setPage(null);
    if(lowerAtStart)body.tool_change_id=toolPark.id;
    const probeSequence=mechanical?'1 pomiar narzędzia · mapa Z ze Ścieżek':`odniesienie + ${grid.columns*grid.rows} punktów Z`;
    const stockCheck=mechanical?'Potwierdź, że płytka i mocowanie nie zmieniły położenia.':'Sprawdź styk we wszystkich punktach siatki i wolną miedź do 1,75 mm poza obrysem płytki.';
    const gridTravel=mechanical?'':` Podnoszenie Z i ruch XY z posuwem ${limits.map_travel_mm_min} mm/min. Przejazd ${probeNumber(limits.map_clearance_mm)} mm nad ostatnim punktem. Zjazd do ${probeNumber(reach.travel)} mm, możliwy spadek do ${probeNumber(reach.drop)} mm.`;
    const description=`${!measureOnly&&reviewKey?`AKCEPTACJA ZWĘŻENIA PADÓW: ${review.removedAreaMm2.toFixed(3)} mm² projektowanej miedzi zostanie usunięte w czerwonych obszarach podglądu. Zmianie ulegną pady i ścieżki; parametry elektryczne oraz lutowalność mogą się zmienić.\n\n`:''}${titles[stageId]}${!measureOnly&&stageId==='isolation'?` · ${isolationPasses} przejazd${isolationPasses===2?`y · zakładka ${isolationOverlapPercent}%`:''}${toolWidth?` · pas ${isolationPasses===2?'do ':''}${nominalWidth.toFixed(3)} mm`:''}`:''}${outlineFeed&&!measureOnly?` · obrys frezem V ${probeNumber(outlineFeed)} mm/min`:''}${depthPasses>1?` · ${depthPasses} przejścia w głąb`:''}${profile?` · ${profile.name}`:''}${measureOnly?'':` · laminat ${thickness} mm`}.\n\n${measureOnly?'Pomiar Z bez frezowania i bez wymagania gotowego CAM.':'Panel przygotuje przejazdy i zmierzy Z. Po pomiarze wróci do X/Y 0,0, 2 mm nad materiałem. Start pliku z karty wymaga osobnego potwierdzenia.'}\nPomiar: ${probeSequence}. ${stockCheck} Pierwszy pomiar pod bieżącym X=${cnc.position[0].toFixed(3)}, Y=${cnc.position[1].toFixed(3)}. Zjazd do styku: maks. ${probeNumber(referenceDistance)} mm${firstProbe?`, od Z=${firstProbe.start[2].toFixed(3)} do Z=${firstProbe.targetZ.toFixed(3)} mm`:''}. Posuw sondowania Z: ${limits.z_feed_mm_min} mm/min.${gridTravel} Sprawdź prześwit nad mocowaniami. Wyłącz wrzeciono przed pomiarem i ustaw narzędzie blisko nad miedzią. Sprawdź całe pole pomiaru i przewód sondy na obudowie wrzeciona. Pozostań przy wyłączniku.${stageId==='outline'&&!measureOnly?' Dla otworów montażowych użyj frezu skrawającego czołem.':''}${stageId==='drilling'?' Każda kolejna średnica wymaga wymiany wiertła i osobnego uruchomienia.':''}`;
    const scheduled=!measureOnly&&stageId==='isolation'?[
      ...cutPasses.map((row,i)=>`Ścieżki ${i+1} · ${formatPassSettings(row)}`),
      ...(profile?.outline_passes||[]).map((row,i)=>`Obrys ${i+1} · ${formatPassSettings(row)}`),
    ]:[];
    const summary=[
      ...(!measureOnly&&toolValues?.rapidZ?[(stageId==='drilling'?'Między otworami':'Między cięciami')+' · '+mechanicalSummary(toolValues)]:[]),
      `${titles[stageId]}${profile?` · ${profile.name}`:''} · ${probeSequence}`,
      ...(!mechanical?[`Prześwit ${probeNumber(limits.map_clearance_mm)} mm nad ostatnim punktem. Sprawdź, czy laminat i uchwyty nie wystają wyżej na drodze do kolejnego punktu.`]:[]),
      ...(!measureOnly&&!mechanical&&isolation.overcutMm?[`Zakładka na styku · ${probeNumber(isolation.overcutMm)} mm`]:[]),
      ...(!measureOnly&&stageId==='isolation'&&cutPasses.some(p=>p.travel)?[
        'Izolacja użyje ustawień przejazdów z profilu. Sprawdź prześwit nad mocowaniami.',
        ...cutPasses.map((row,i)=>'Przejazd '+(i+1)+' · '+(formatPassTravel(row.travel)||'Ustawienia stanowiska')),
      ]:!measureOnly&&stageId==='isolation'&&limits.isolation_rapid_z?[
        `Szybki ruch Z ${limits.isolation_rapid_z} mm/min. `+
        (limits.isolation_approach_mm&&limits.isolation_rapid_z>profile?.conditions?.plunge
          ?`Zwolnienie ${probeNumber(limits.isolation_approach_mm)} mm nad lokalną powierzchnią z mapy Z do ${profile.conditions.plunge} mm/min.`
          :'Cały zjazd z posuwem zagłębiania z profilu.')
      ]:[]),
      ...(lowerAtStart?[`Panel najpierw opuści narzędzie o ${toolPark.dropMm} mm, potem zmierzy Z. Sprawdź, czy pod końcówką jest ponad ${toolPark.dropMm} mm wolnej drogi.`]:[]),
      measureOnly?'Pomiar Z bez frezowania.':'Panel zmierzy Z i zaparkuje w 0,0, 2 mm nad PCB. Start z SD potwierdzisz osobno.',
      ...(mechanical?[]:[gridTravel.trim()]),
      'Punkt odniesienia na nienaruszonej miedzi · X −1 mm, Y −1 mm. '+stockCheck,
      'Wyłącz wrzeciono. Sprawdź mocowanie, prześwit, styk i przewód sondy. Pozostań przy wyłączniku.',
      ...(!measureOnly?['Po etapie narzędzie zaparkuje około 17 mm nad PCB. Sprawdź dostępny skok Z w górę.']:[]),
      ...(!measureOnly&&reviewKey?[`Potwierdzasz usunięcie ${review.removedAreaMm2.toFixed(3)} mm² miedzi z zaznaczonych padów i ścieżek.`]:[]),
    ].join('\n\n');
    ask(measureOnly?'project_measure':'project_execute',{baseMapId:body.baseMapId,description:summary,details:description+(scheduled.length?`\n\n${scheduled.join('\n')}`:'')+
      (!measureOnly?'\nPo obróbce narzędzie wróci z wyłączonym wrzecionem do punktu pierwszego pomiaru Z. Punkt musi leżeć na nienaruszonej miedzi poza torem obróbki.':'')+
      (!measureOnly&&millingTime?`\nSzacowany czas frezowania: ${millingTime}.`:''),
      execute:async()=>{setError('');try{return await(await api(`/api/pcb-projects/${measureOnly?'measure':'execute'}`,{method:'POST',body:JSON.stringify(body)})).json();}catch(cause){setError(cause.message);throw cause;}}});
  }
  const problem=current?.phase==='failed'&&!probeFailure?current.error:currentStage?.error||currentStage?.report?.checks?.findings?.[0]?.message;
  const phase=running?current.phase:stage?.done&&settingsMatch?'completed':current?.phase==='measured'?'measured':currentStage?.state==='running'?'preparing':'ready';
  const sdPaused=sdActive&&cnc.state?.startsWith('Hold');
  const measuringPark=cnc.z_probe?.attempt?.phase==='parking'&&!cnc.z_probe?.completed;
  const text=park?.action==='project_sd_restore_park'?'Postój po resecie':phase==='tool_lowering'?'Zjazd z pozycji wymiany narzędzia':sdActive
    ? sd.phase==='ready'&&sd.reusedMapId?'SD gotowe · mapa Z ze Ścieżek'
    : !liveSd&&['reconnecting','running'].includes(sd.phase)?(sd.retryEnabled?'Ponowne łączenie z CNC':'Łączenie wstrzymane'):sdPaused?'Plik SD wstrzymany':
      sd.phase==='running'&&sd.finishSignalAt!=null?'Sprawdzanie pozycji końcowej':sdPhases[sd.phase]||'Etap na karcie SD'
    : ({preparing:'Przygotowanie przejazdów',loading:'Przygotowanie narzędzia',probing:mechanical?'Pomiar Z narzędzia':usingMap?'Sprawdzanie mapy Z ze Ścieżek':measuringPark?'Pomiar Z · parkowanie X0 Y0':cnc.z_probe?.attempt?.phase==='reference'?'Szukanie powierzchni Z przed mapą':`Pomiar Z · ${cnc.z_probe?.completed||0}/${cnc.z_probe?.total||1}`,cutting:job.state==='paused'?'Etap wstrzymany':job.tool_returning?'Powrót do punktu wymiany':'Trwa obróbka',completed:'Etap wykonany',measured:'Pomiar Z zakończony · bez obróbki',ready:reviewKey&&!reviewAccepted?'Sprawdź zwężenie padów':blocked?'Geometria zablokowana':canExecute?'Gotowe do pomiaru Z':'Przygotowanie stanowiska'}[phase]||'Etap zatrzymany');
  const missedPark=probeFailure?.attempt?.phase==='parking';
  const probeDetails=probeFailure&&<details class="probe-recovery" open><summary>Poprzedni pomiar Z: brak styku{probeFailure.code==='ALARM:5'?' (ALARM:5)':''}</summary><p>{missedPark?'Brak styku w punkcie parkowania X0 Y0. Pomiar siatki nie rozpoczął się.':probeFailure.reference?'Przerwano pomiar odniesienia Z. Frezowanie nie rozpoczęło się.':'Przerwano pomiar siatki. Mapa Z nie jest ważna.'}</p>{probeFailure.attempt&&<p class="probe-travel">Tamta próba: X={probeFailure.attempt.start[0].toFixed(3)}, Y={probeFailure.attempt.start[1].toFixed(3)} · Z {probeFailure.attempt.start[2].toFixed(3)} → {probeFailure.attempt.targetZ.toFixed(3)} mm · maks. {probeFailure.attempt.distanceMm.toFixed(2)} mm.</p>}<p>{missedPark?'Sprawdź, czy pod X0 Y0 jest ciągła miedź i czy działa sonda. Przed przesunięciem XY sprawdź prześwit narzędzia.':'Ustaw frez nad ciągłą miedzią, blisko powierzchni, i sprawdź obwód sondy. Odległość od miedzi musi być mniejsza niż dozwolony zjazd. Odczyt Z sam nie mierzy tej odległości.'}</p>{onMove&&<button type="button" class="text-button" disabled={controller.active.value||!!controller.pending.value} onClick={onMove}>Ustaw wysokość w Ruchu</button>}</details>;
  const toolReturn=<>
      {stage?.operation&&stageId!=='isolation'&&<p class="project-hint">{stage.operation.title}{stageId==='drilling'?` · wiertło ${(stage.index||0)+1}/${stage.total}`:''}</p>}
      {!running&&current?.phase==='completed'&&toolPark?.id===current.id&&<p class="project-success">Zaparkowano do wymiany. Zaczekaj, aż wrzeciono się zatrzyma.</p>}
  </>;
  const padReview=reviewKey&&!running&&!candidate&&<div id="stage-field-pads" tabIndex={-1} class="pad-trim-review" role="region" aria-label="Akceptacja zwężenia padów"><strong>{!reviewAccepted&&<IconAlertCircleFilled size={17} aria-hidden="true"/>}Frez wejdzie w ciasne szczeliny</strong><p>Czerwone pola: usuwana część padów i ścieżek · {review.removedAreaMm2.toFixed(3)} mm². Podgląd pokazuje przewidywany wynik dla tego profilu.</p><label><input type="checkbox" checked={reviewAccepted} disabled={!previewMatches||controller.active.value||busy} onChange={e=>setAcceptedReview(e.currentTarget.checked?reviewKey:'')}/><span>Akceptuję zwężenie padów i ścieżek pokazane na czerwono.</span></label></div>;
  const drawing=stagePreview(stageId,visual,sourceGeometry,platedSlots);
  const slotNote=drawing?.slots?.length?` · otwory podłużne: ${drawing.slots.length}`:'';
  const preview=visual?<ToolpathPreview geometry={drawing} probePoints={points} findings={currentStage?.report?.checks?.findings||[]} recoveryPoint={recovery?.point} showDatum probeReadingsHistorical={historical} mobile={mobile} compactLabel={`${titles[stageId]} · ${box[2]-box[0]} × ${box[3]-box[1]} mm · ${mechanical?'Punkt Z w X −1, Y −1 mm':`${points.length} punktów Z + odniesienie`}${geometry&&currentStage?' · przejazdy CAM':' · layout PCB'}${slotNote}`}/>:<p class="preview-placeholder">{sourceError||'Wczytywanie layoutu PCB…'}</p>;
  const measure=<button type="button" class={mobile?'mobile-stage-measure':'text-button'} disabled={!canMeasure} aria-label="Zmierz mapę Z bez frezowania"
    aria-describedby={!canMeasure?'project-measure-readiness':undefined}
    title={readiness.measure.map(item=>item.text).join('\n')||'Pomiar Z bez frezowania'} onClick={()=>execute(true)}>
    {mobile?<><IconFocus2 size={18} aria-hidden="true"/>Zmierz mapę Z</>:'Zmierz mapę Z bez frezowania'}
  </button>;
  const preparePreview=!running&&!candidate&&(problem||!settingsMatch||stage?.stale||blocked)&&
    <button type="button" class="text-button" disabled={controller.active.value||busy||!readyStock||!profile||!capability?.available||!!profileError||mountingRequired}
      onClick={prepare}>Ponów przygotowanie</button>;
  const reloadPreview=previewError&&<button type="button" class="text-button" onClick={()=>setPreviewRevision(value=>value+1)}>Wczytaj podgląd ponownie</button>;
  const geometryActions=<div id="stage-field-geometry" tabIndex={-1}>
    {stepFor('geometry')&&<RequirementNote item={stepFor('geometry')}/>}
    {sourceError&&<button type="button" class="text-button" onClick={onReloadSource}>Wczytaj podgląd PCB ponownie</button>}
    {reloadPreview}{preparePreview}
    {stage?.stale&&!running&&<p class="project-hint" role="status">Program nieaktualny — wybierz „Ponów przygotowanie”.</p>}
    {(!candidate&&problem||error)&&!stepFor('geometry')&&<p class="stage-error" role="alert">{error||problem}</p>}
  </div>;
  const mountingControl=throughControl&&<div id="stage-field-mounting" tabIndex={-1}>
    {stepFor('mounting')&&<RequirementNote item={stepFor('mounting')}/>}
    {throughControl}
  </div>;
  const sdArgs=sd&&{cycle_id:sd.id,confirmed:true};
  const canConfirmSd=sdActive&&sd.phase==='review'&&sd.canConfirmPass;
  const groupedSd=sd?.lastPassNumber>sd?.passNumber;
  const sdPassLabel=groupedSd?`Przejazdy ${sd.passNumber}–${sd.lastPassNumber}`:`Przejazd ${sd?.passNumber}`;
  const confirmMoves=canConfirmSd&&(sd.finishedFiles??sd.finished)+1<(sd.totalFiles??sd.total)&&!sd.nextPassPauses;
  const confirmLabel=confirmMoves?'Potwierdź i kontynuuj':groupedSd?'Potwierdź przejazdy':'Potwierdź przejazd';
  const stop=<button type="button" class="stop" disabled={!controller.known.value} onClick={()=>controller.send({action:'project_cycle_stop'},true)}><IconPlayerStop size={18}/>Stop etapu</button>;
  const sdActions=sdActive&&<div class="stage-actions">
    {park&&<button type="button" class="primary" disabled={!controller.known.value||!park.valid(cnc)||!!controller.pending.value}
      onClick={()=>ask(park.action,{...park.payload,park})}>{park.label}</button>}
    {canConfirmSd&&<button type="button" class="primary" disabled={!liveSd||cnc.state!=='Idle'||cnc.probe_triggered!==false||!!controller.pending.value}
      onClick={()=>ask('project_sd_confirm_pass',{...sdArgs,file:sd.file,label:confirmLabel,passLabel:sdPassLabel,continues:confirmMoves})}>
      <IconCheck size={18}/>{confirmLabel}
    </button>}
    {canStartSd&&!park&&<button type="button" class="primary" disabled={sdStartReasons.length>0} aria-describedby={items.length?'project-execution-readiness':undefined}
      onClick={()=>ask('project_sd_start',{...sdArgs,expected_file:sd.file,passLabel:sdPassLabel,first:sd.phase==='ready'})}><IconPlayerPlay size={18}/>{sd.phase==='ready'?'Start z SD':sd.phase==='upload_failed'?'Ponów wgranie':'Następny plik'}</button>}
    {sd.phase==='review'&&sd.canRetryFile&&!park&&<button type="button" class={canConfirmSd?undefined:'primary'}
      disabled={!liveSd||cnc.state!=='Idle'||cnc.probe_triggered!==false||!!controller.pending.value}
      onClick={()=>ask('project_sd_start',{...sdArgs,expected_file:sd.file,file:sd.file,passLabel:sdPassLabel})}>Ponów plik</button>}
    {sd.phase==='running'&&liveSd&&<button type="button" disabled={!!controller.pending.value||(sdPaused&&cnc.state!=='Hold:0')}
      onClick={()=>sdPaused?ask('project_sd_resume',sdArgs):controller.send({action:'project_sd_pause',...sdArgs},true)}>
      {sdPaused?<IconPlayerPlay size={18}/>:<IconPlayerPause size={18}/>} {sdPaused?'Wznów':'Pauza'}
    </button>}
    {!liveSd&&!sd.retryEnabled&&<button type="button" disabled={!controller.known.value||!!controller.pending.value}
      onClick={()=>controller.send({action:'project_sd_reconnect',...sdArgs},true)}>Połącz ponownie</button>}
    {stop}
  </div>;
  const primary=sdActive?sdActions:stage?.done&&settingsMatch&&!running
    ? <p class="project-success"><IconCheck size={18}/>{toolPark&&toolPark.id===current?.id?'Etap wykonany · zaparkowano do wymiany':'Etap wykonany'}</p>
    : running
      ? <div class="stage-actions">{stop}{phase==='cutting'&&!job.parked_pass&&<button type="button" disabled={!cnc.fresh} onClick={()=>job.state==='paused'?ask('job_resume'):controller.send({action:'job_pause',job_id:job.id},true)}>{job.state==='paused'?<IconPlayerPlay size={17}/>:<IconPlayerPause size={17}/>}{job.state==='paused'?'Wznów':'Pauza'}</button>}</div>
      : candidate?null:<button type="button" class="primary project-primary" aria-describedby={items.length?'project-execution-readiness':undefined}
        title={readiness.execute.map(item=>item.text).join('\n')||'Przygotuj przejazdy i zmierz Z'} disabled={!canExecute} onClick={()=>execute()}><IconFocus2 size={18}/> Przygotuj SD</button>;
  const sheetTitles={
    custom:'Grubość laminatu',requirements:'Przed startem',
    geometry:reviewKey?'Zwężenie padów i ścieżek':mechanical?'Podgląd PCB i punkt Z':'Podgląd PCB i punkty Z',
    probe:page?.target==='tool-reference'?'Punkt odniesienia Z':'Styk sondy Z',
  };
  const sheet=page&&visible&&<MobileSheet id="stage-details" title={sheetTitles[page.id]} open scrollable
    pageKey={page.id} onClose={()=>setPage(null)} onBack={page.back?()=>setPage({id:'requirements'}):undefined}
    initialSelector={page.target&&`#stage-field-${page.target}`}>
    <div class="stage-detail-record">
      {page.id==='custom'&&customStock}
      {page.id==='requirements'&&(items.length?
        <StageReadinessList items={items} onSelect={openRequirement} expanded hasDiagnostic={hasDiagnostic}/>:
        <p class="project-hint" role="status">Wszystkie warunki spełnione.</p>)}
      {page.id==='probe'&&<>
        {stepFor(page.target)&&<RequirementNote item={stepFor(page.target)}/>}
        {page.target==='tool-reference'&&toolReference&&<p>Punkt odniesienia · X {probeNumber(toolReference[0])} mm · Y {probeNumber(toolReference[1])} mm</p>}
        {onMove&&<button type="button" class="text-button" disabled={controller.active.value||!!controller.pending.value}
          onClick={()=>{setPage(null);onMove();}}>Przejdź do Ruchu</button>}
      </>}
      {page.id==='geometry'&&<>
        {preview}
        {padReview}
        {mobile&&<ProbeDeltaReadings probePoints={points} historical={historical}/>}
        {geometryActions}
        {hasDiagnostic&&!cnc.preview&&measure}
      </>}
    </div>
  </MobileSheet>;
  const completed=phase==='probing'?mechanical?Number(cnc.z_probe?.state==='completed'):cnc.z_probe?.completed||0:job.acknowledged||0;
  const total=phase==='probing'?mechanical?1:cnc.z_probe?.total||0:job.total||0;
  const duration=millingTime&&!(running&&current.measureOnly)&&<div class={`stage-duration${remaining?' with-remaining':''}`}>
    <div><span>Obróbka</span> <strong>≈ {millingTime}</strong></div>
    {remaining&&<div><span>Pozostało</span> <strong>≈ {remaining}</strong></div>}
    <FieldHelp id={`stage-${stageId}-duration`} label="Czas obróbki">
      <p>Szacunek dla bieżącego narzędzia obejmuje przejazdy i skrawanie. Pomiar Z, wgrywanie plików i oczekiwanie na operatora wydłużą pracę.</p>
      <p>Po pomiarze Z czas obejmuje wszystkie pliki SD tego etapu. Pozostały czas zależy od odczytu pliku i długości ruchów. Sterownik może czytać polecenia z wyprzedzeniem.</p>
    </FieldHelp>
  </div>;
  const progress=sdActive?<div class="sd-stage-progress">
    <small>SD · przejazdy {sd.finished}/{sd.total}{sd.phase==='running'&&liveSd&&Number.isFinite(sd.percentRead)?` · odczyt pliku ${Math.round(sd.percentRead)}%`:''}</small>
    {groupedSd&&<small>{sdPassLabel} w jednym pliku</small>}
    <progress max={sd.total||1} value={sd.finished} aria-label="Ukończone przejazdy z karty SD"/>
  </div>:<progress max={total||1} value={completed} aria-label="Postęp etapu"/>;
  if(!running&&!sdActive&&!candidate){
    const warnings=items.filter(item=>!['stock','xy','grid','mounting','busy'].includes(item.key)&&
      !(cnc.preview&&(item.key==='offline'||(item.key==='tool'&&stageId==='isolation'&&profile&&!profile.model))));
    return <section class="prep-layout" aria-label="Przygotowanie i wykonanie etapu">
      {sheet}
      <div class="prep-plot">
        {reviewKey||blocked||probeFailure||phase==='measured'?preview:
          <PreparationPlot mechanical={mechanical} geometry={sourceGeometry} slots={platedSlots} side={side} error={sourceError} onRetry={onReloadSource}
            onPreview={()=>setPage({id:'geometry'})}/>}
        {probeDetails}
        {(reviewKey||blocked||probeFailure||phase==='measured')&&<button type="button" class="text-button"
          aria-haspopup="dialog" onClick={()=>setPage({id:'geometry',target:reviewKey?'pads':undefined})}>
          {reviewKey?(reviewAccepted?'Sprawdź akceptację padów':'Sprawdź zwężenie padów'):mechanical?'Podgląd PCB i punkt Z':'Podgląd PCB i punkty Z'}
        </button>}
      </div>
      <div class="prep-controls">
        <div class="prep-summary">
          <h3>{profile?.name||'Brak profilu'}</h3>
          {!stage?.done&&<span title={estimated.error||'Czas obróbki bez pomiaru Z'}>
            {millingTime?'≈ '+millingTime:estimated.label}
          </span>}
        </div>
        {setup}
        {mountingControl}
        {toolReturn}
        {estimated.retry&&<div role="status" class="plan-error">{estimated.error}
          <button type="button" class="text-button" onClick={estimated.retry}>Przelicz czas</button>
        </div>}
        {phase==='preparing'&&<p role="status">{text}</p>}
        {hasDiagnostic&&stage?.done&&!baseGrid&&!cnc.preview&&<>{measure}{!canMeasure&&<p class="project-hint">{readiness.measure[0]?.text}</p>}</>}
        {phase==='measured'&&<p class="project-success" role="status">{text}</p>}
        {(problem||error)&&<p class="stage-error" role="alert">{error||problem}</p>}
        {warnings.length>0?<StageReadiness items={warnings} onSelect={openRequirement}
          onAll={()=>setPage({id:'requirements'})} hasDiagnostic={hasDiagnostic}/>:
          <span hidden id="project-execution-readiness">{readiness.execute.map(item=>item.text).join(' ')}</span>}
        <span hidden id="project-measure-readiness">{readiness.measure.map(item=>item.text).join(' ')}</span>
        {primary}
      </div>
    </section>;
  }
  return <section class={`project-operation stage-workspace${running?' operation-running':''}`} aria-label="Przygotowanie i wykonanie etapu">
    {sheet}
    <div class="operation-layout">{!(mobile&&running)&&<div class="operation-visual">
      {preview}
      {!mobile&&probeDetails}
    </div>}{mobile&&recovery&&(probeFailure||points.some(point=>Number.isFinite(point.z)))&&
      <MobileDisclosure label="Odczyty Z" icon={IconFocus2} visible={visible}>{probeDetails}<ProbeDeltaReadings probePoints={points} historical={historical}/></MobileDisclosure>}
    {!recovery&&<div class="operation-controls">
      {(!mobile||running||!items.length)&&<div class="stage-tool-heading">{!mobile&&<h3>{titles[stageId]}</h3>}<span class="stage-status" role="status">{mobile&&running&&job.parked_pass?'Oczekiwanie na przejazd':text}</span></div>}
      {stageId==='drilling'&&capability?.available&&capability.count>0&&<p class="project-hint">
        Otwory THT · {capability.count} szt.{capability.diametersMm?.length>0&&' · '+capability.diametersMm.map(d=>'Ø'+probeNumber(d)+' mm').join(', ')}
      </p>}
      {duration}
      {sdActive&&<div class="mobile-operation-progress">{progress}{(parkMessage||sd.error)&&<p class={parkMessage?'project-hint':'project-hint sd-stage-warning'} role="status">
        {canConfirmSd&&liveSd&&cnc.probe_triggered?'Rozewrzyj wejście sondy przed potwierdzeniem przejazdu.':parkMessage||sd.error}
      </p>}</div>}
      {mobile&&running&&!sdActive&&phase!=='tool_lowering'&&<div class="mobile-operation-progress">{total>0&&<small>{completed} / {total}{phase==='cutting'?' poleceń przyjętych przez sterownik':''}</small>}{progress}</div>}
      {!mobile&&running&&<>
        {!sdActive&&phase!=='tool_lowering'&&progress}
        {primary}
        {!sdActive&&<ParkedPass controller={controller} job={job}/>}
      </>}
      {!canMeasure&&<span hidden id="project-measure-readiness">{readiness.measure.map(item=>item.text).join(' ')}</span>}
      <StageReadiness items={items} onSelect={openRequirement} onAll={mobile?()=>setPage({id:'requirements'}):undefined} hasDiagnostic={hasDiagnostic}/>
      {mobile&&primary}
      {mobile&&running&&!sdActive&&<ParkedPass controller={controller} job={job}/>}

    </div>}</div>
  </section>;
}

function RequirementNote({item}) {
  return <div class="stage-requirement-note">
    <span class="project-field-warning"><IconAlertCircleFilled size={17} aria-hidden="true"/>{item.label}</span>
    {item.reasons.map(reason=><p class="project-hint" key={reason}>{reason}</p>)}
  </div>;
}
