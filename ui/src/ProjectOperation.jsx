import {useEffect,useState} from 'preact/hooks';
import {IconAlertCircleFilled,IconPlayerPlay,IconPlayerPause,IconPlayerStop,IconCheck,IconAdjustments,IconFocus2,IconLayersIntersect,IconTool} from '@tabler/icons-preact';
import {AppSelect} from './AppSelect.jsx';
import {formatPassCorners,formatPassSettings,ParkedPass,profileCutPasses} from './Profiles.jsx';
import {ProbeDeltaReadings,ToolpathPreview} from './CamPanel.jsx';
import {stagePreview} from './outline-preview.js';
import {cleanupMapId,projectActionLabel} from './project-setup.js';
import {createSurfacePlan,defaultSurfaceSettings} from './surface-plan.js';
import {projectReadiness,projectReadinessItems,sdStartReadiness,firstProbePlan,projectProbeFailure} from './project-readiness.js';
import {probeDistanceLimit,probeNumber,probeSettings} from './probe-settings.js';
import {parkingProbePlan,projectProbeReadings} from './probe-readings.js';
import {parkAction,parkHint} from './sd-park-recovery.js';
import {isolationComparison,millingSeconds,stageEstimate} from './milling-time.js';
import {MobileDisclosure,MobileRow,MobileSheet} from './MobileSheet.jsx';
import {Disclosure,FieldHelp} from './FieldHelp.jsx';
import {StageReadiness,StageReadinessList} from './StageReadiness.jsx';

import {CleanupSettings,Overcut} from './FinishingSettings.jsx';
const titles={cleanup:'Czyszczenie',isolation:'Ścieżki',drilling:'Otwory THT',outline:'Obrys'};

export function OptimizationSummary({comparison}){
  if(!comparison)return null;
  return <Disclosure title="Optymalizacja ścieżek" className="stage-geometry-disclosure">
    <p>Komendy CAM · <strong>{comparison.commands}</strong></p>
    {comparison.distance && <p>Długość cięcia · <strong>{comparison.distance} mm</strong><br/>
      Zagłębienia · <strong>{comparison.entries}</strong><br/>
      Wspólne cięcia na warstwę · <strong>{comparison.shared} mm</strong></p>}
    <p>Szacowany czas przed kompensacją Z<br/>
      Przed optymalizacją · <strong>{comparison.before}</strong><br/>
      Po optymalizacji · <strong>{comparison.after}</strong></p>
    {comparison.tolerance&&<p>Tolerancja uproszczenia wynosi {comparison.tolerance} mm.</p>}
    {comparison.groundToEdge&&<p>Masa dochodzi do krawędzi. Płytkę wytnie frez w etapie „Obrys”.</p>}
  </Disclosure>;
}

const sdPhases={
  parking:'Powrót do 0,0 · Z +2 mm', ready:'Pomiar Z gotowy', waiting:'Oczekuje na kolejny przejazd',
  reconnecting:'Sprawdzanie gotowości do startu SD',
  between:'Przygotowanie pliku SD', uploading:'Wgrywanie pliku na SD', upload_failed:'Błąd wgrywania',
  running:'Sterownik wykonuje plik SD', review:'Wynik przejazdu niepotwierdzony',
  stopping:'Zatrzymywanie pliku', stopping_reset:'Potwierdzanie zatrzymania',
  stop_unconfirmed:'Zatrzymanie niepotwierdzone',
};
const isolationChoices=[
  {value:'0',label:'1 przejazd'},
  {value:'50',label:'2 przejazdy · zakładka 50%'},
  {value:'75',label:'2 przejazdy · zakładka 75%'},
];

function StageDetailsSheet({visible,summary,entries,page,onOpen,onClose,onSelect,onBack}) {
  const record=entries.find(entry=>entry.id===page?.id);
  return <>
    <MobileRow label="Szczegóły etapu" icon={IconAdjustments} value={summary}
      expanded={!!page&&visible} onClick={onOpen}/>
    <MobileSheet id="stage-details" title={record?.title||'Szczegóły etapu'} open={!!page&&visible}
      scrollable={record?.id==='geometry'} onClose={onClose} pageKey={page?.id} onBack={record?onBack:undefined}
      initialSelector={page?.target&&`#stage-field-${page.target}`}>
      {page&&visible&&(record?<div class="stage-detail-record">{record.content}</div>
        :<div class="stage-detail-menu">{entries.filter(entry=>entry.id!=='requirements').map(entry=><MobileRow key={entry.id} label={entry.label}
          value={entry.value} icon={entry.alert?IconAlertCircleFilled:entry.icon} alert={entry.alert} opensDialog={false} onClick={()=>onSelect(entry.id)}/>)}</div>)}
    </MobileSheet>
  </>;
}

export function ProjectOperation({controller,ask,api,setupId,stageId,stage,busy,xyReady,grid,onGrid,edgeMidpoints,onEdgeMidpoints,through,platedSlots=[],sourceGeometry,sourceError,profile,thickness,capability,profileError,prepare,onProfile,profiles=[],onMove,isolation,cleanup,baseDone,skipCleaning,onIsolationOverlap,mobile=false,visible=true,throughControl,delivery='stream',onPreparation,onOpenProfiles,onProbeSettings,onReloadSource}){
  const [geometry,setGeometry]=useState(null),[error,setError]=useState(''),[acceptedReview,setAcceptedReview]=useState('');
  const [previewError,setPreviewError]=useState(false),[previewRevision,setPreviewRevision]=useState(0);
  const [page,setPage]=useState(null);
  useEffect(()=>{if(!visible||!mobile)setPage(null);},[visible,mobile]);
  const cnc=controller.cnc.value,job=cnc.job||{},cycle=cnc.project_cycle;
  const current=cycle?.setupId===setupId&&cycle?.stage===stageId?cycle:null;
  const running=current?.active;
  const sd=cnc.project_sd?.id===current?.id?cnc.project_sd:null;
  const sdActive=!!sd?.active;
  const park=parkAction(sd);
  const parkMessage=parkHint(sd);
  const useSd=delivery==='sd';
  const {isolationPasses,isolationOverlapPercent}=isolation;
  const stagePasses=stage?.isolationPasses??1;
  const stageOverlap=stage?.isolationOverlapPercent??(stagePasses===2?50:0);
  const cleaning=stageId==='cleanup';
  const mechanical=stageId==='drilling'||stageId==='outline';
  const settingsMatch=!stage||mechanical||(
    stagePasses===isolationPasses&&stageOverlap===isolationOverlapPercent&&
    (stage.overcutMm??0)===(isolation.overcutMm??0)&&
    (!cleaning||Object.keys(cleanup).every(key=>cleanup[key]===stage.cleanup?.[key])));
  const currentStage=settingsMatch&&!stage?.stale?stage:null;
  const candidate=cnc.project_recovery;
  const recovery=candidate&&stageId===candidate.stage&&candidate.setupId===setupId?candidate:null;
  const loaded=currentStage?.loaded&&job.pcb_flow?.id===currentStage.camId;
  const toolWidth=profile?.model&&Number.isFinite(profile.depth)?profile.model.intercept_mm+profile.model.slope*profile.depth:null;
  const stepover=isolationPasses===2?toolWidth*(100-isolationOverlapPercent)/100:0;
  const nominalWidth=toolWidth+stepover;
  const outlineFeed=stageId==='isolation'?profile?.outline_feed:null;
  const depthPasses=cleaning?cleanup.passes:stageId==='isolation'?(profile?.depth_passes??1):1;
  const visual=(currentStage?geometry:null)||sourceGeometry,box=visual?.bounds;

  const extraPoints=stageId==='outline'&&edgeMidpoints;
  const diameter=stageId==='outline'?Number(profile?.values?.millDiameterMm||1):0;
  const margin=mechanical?Math.max(1,diameter/2+.25):0;
  const sourceBounds=box?{X:[box[0],box[2]],Y:[box[1],box[3]]}:null;
  const camBounds=loaded?job.bounds_mm:currentStage?.operation?.boundsMm||currentStage?.report?.boundsMm;
  const bounds=mechanical?sourceBounds:camBounds||sourceBounds;
  const area=cleaning&&currentStage?.report?.probeArea?currentStage.report.probeArea:box&&mechanical?{X:[box[0]-margin,box[2]+margin],Y:[box[1]-margin,box[3]+margin]}:bounds;
  const samples=extraPoints?3:2;
  const plan=bounds&&area?createSurfacePlan(bounds,{...defaultSurfaceSettings(bounds),area,...(mechanical?{columns:samples,rows:samples}:grid),perimeterOnly:extraPoints}):null;
  const hasPark=stageId==='isolation'&&[...(profile?.cut_passes||[]),...(profile?.outline_passes||[])].some(row=>row.stop_before);
  const knownArea=mechanical||camBounds&&currentStage?.profile?.fingerprint===profile?.fingerprint;
  const parkingProbe=parkingProbePlan(knownArea?plan?.area:null,cnc.position,useSd||hasPark);
  const parkingNote=parkingProbe==='planned'?'Sprawdź ciągłość miedzi w X0 Y0. Panel zmierzy tam Z przed siatką.':
    parkingProbe==='conditional'?'Sprawdź miedź w X0 Y0. Jeśli punkt wypadnie poza siatką, panel zmierzy go osobno.':'';
  const [showGrid,setShowGrid]=useState(false);
  const [acceptedMap,setAcceptedMap]=useState(null);
  const surface=cnc.surface_map;
  const reusable=cleaning&&baseDone&&cleanupMapId(cnc,setupId,currentStage);
  const reuse=!!reusable&&acceptedMap===reusable;
  const usingMap=reuse||!!(running&&current.reusedMapId&&current.reusedMapId===surface?.id);
  useEffect(()=>setAcceptedMap(null),[stage?.camId,surface?.id,settingsMatch,baseDone]);
  const points=usingMap?surface.samples:projectProbeReadings(plan?.points||[],cnc,setupId,stageId,parkingProbe==='planned'&&!current?.measureOnly);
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
  const lastPoint=plan?.points?.at(-1);
  const liveSd=cnc.connected&&cnc.fresh&&cnc.transport==='wifi';
  const motion=mechanical?currentStage?.operation?.millingMotion:currentStage?.report?.millingMotion;
  const startXY=useSd?[0,0]:reuse?cnc.position?.slice(0,2):lastPoint?[lastPoint.x,lastPoint.y]:undefined;
  const comparison=stageId==='isolation'&&currentStage?.profile?.fingerprint===profile?.fingerprint&&
    isolationComparison(currentStage?.report,limits,cnc.info,startXY);
  const previewSeconds=currentStage?.state==='ready'&&!currentStage.done&&currentStage.profile?.fingerprint===profile?.fingerprint
    ?millingSeconds(motion,limits,cnc.info,{startXY}):null;
  const {total:millingTime,remaining}=stageEstimate({sd,live:liveSd,previewSeconds});
  const referenceDistance=probeDistanceLimit(cnc);
  const gridDistance=probeDistanceLimit(cnc,1.4);
  const probeFailure=projectProbeFailure(cnc,setupId);
  const blocked=currentStage?.state==='blocked'&&currentStage.profile?.fingerprint===profile?.fingerprint;
  const review=stageId==='isolation'&&currentStage?.profile?.fingerprint===profile?.fingerprint?currentStage?.report?.padTrimReview:null;
  const reviewKey=review?.requiresAcceptance?`${stage.camId}:${review.id}`:'';
  const previewMatches=!!geometry&&geometry.padTrimReviewId===review?.id;
  const reviewAccepted=!!reviewKey&&acceptedReview===reviewKey;
  useEffect(()=>setAcceptedReview(''),[stage?.camId,profile?.fingerprint,setupId,thickness,isolationOverlapPercent]);
  const toolReference=setupId&&cnc.project_datum?.setupId===setupId?cnc.project_datum.referenceXY:null;
  const toolPark=cnc.project_datum?.setupId===setupId?cnc.project_datum?.toolChange:null;
  const needsToolLower=!!toolPark&&Array.isArray(cnc.position)&&cnc.position[2]>toolPark.position[2]-toolPark.dropMm+.01;
  const lowerAtStart=needsToolLower&&cnc.position.every((value,index)=>Math.abs(value-toolPark.position[index])<=.01);
  const probePosition=lowerAtStart?[...cnc.position.slice(0,2),cnc.position[2]-toolPark.dropMm]:cnc.position;
  const firstProbe=firstProbePlan({...cnc,position:probePosition},referenceDistance,limits.z_feed_mm_min);
  const mountingRequired=!!throughControl&&!through;
  const readiness=projectReadiness({cnc,known:controller.known.value,pending:controller.pending.value,active:controller.active.value,busy,xyReady,bounds,thickness,profile,profileError,capability,done:stage?.done&&settingsMatch,blocked,geometryError:currentStage?.error||currentStage?.report?.checks?.findings?.[0]?.message,reviewRequired:!!reviewKey,reviewAccepted,previewMatches,previewError,stageId,referenceDistance,referenceFeed:limits.z_feed_mm_min,toolReference:useSd?null:toolReference,mountingRequired});
  if(useSd&&cnc.transport!=='wifi')readiness.execute.push({id:'sd-wifi',text:cnc.connected?
    'Rozłącz USB przyciskiem w górnym pasku. Po ponownym otwarciu okna połączenia wybierz Wi-Fi.':
    'Do pracy z kartą SD wybierz Wi-Fi w oknie połączenia.'});
  if(useSd&&outlineFeed)readiness.execute.push({id:'sd-outline',text:'Wybierz profil ścieżek bez płytkiego obrysu frezem V. Obrys wykonasz osobno.'});
  if(needsToolLower&&!lowerAtStart){
    const reason={id:'tool-reference',text:'Wróć do pozycji wymiany narzędzia lub ustaw Z ręcznie przed pomiarem.'};
    readiness.measure.push(reason);readiness.execute.push(reason);
  }
  const stats=cleaning&&currentStage?.report?.cleanup;
  if(cleaning&&(!baseDone||!geometry?.cleanupCopper?.length||currentStage?.state!=='ready')){
    readiness.execute.push({id:'geometry',text:!baseDone?'Wykonaj Ścieżki przed czyszczeniem.':
      stats&&!stats.removed?'Brak wysp do usunięcia. Pomiń etap.':'Przygotuj podgląd czyszczenia i sprawdź zaznaczone wyspy.'});
  }
  const canMeasure=readiness.measure.length===0,canExecute=readiness.execute.length===0;
  const canStartSd=sdActive&&['ready','waiting','upload_failed'].includes(sd.phase);
  const sdStartReasons=canStartSd?sdStartReadiness(cnc,controller.pending.value):[];
  const showPreflight=!candidate&&!running&&!(stage?.done&&settingsMatch);
  const items=projectReadinessItems(canStartSd?sdStartReasons:showPreflight?readiness.execute:[],
    canStartSd?[]:readiness.measure,{cnc,known:controller.known.value,active:controller.active.value,sourceError,sdStart:canStartSd});
  const hasDiagnostic=showPreflight&&!reuse;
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
      setPage(null);onPreparation(target);
    }else if(target==='connect'){
      setPage(null);
      focusField('connect-cnc',!cnc.connected);
    }else if(target==='settings'){
      setPage(null);onProbeSettings();
    }else if(target==='machine'){
      setPage(null);focusField('cnc-badge',true);
    }else if(mobile){
      const id=target==='tool'?'tool':target==='probe'||target==='tool-reference'?'probe':'geometry';
      setPage({id,target,back:page?.id==='requirements'?'requirements':'overview'});
    }else{
      focusField(`stage-field-${target}`);
    }
  }
  const cutPasses=stageId==='isolation'&&profile?profileCutPasses(profile):[];
  function execute(measureOnly=false){
    if(measureOnly?!canMeasure:!canExecute)return;
    const prepareSd=useSd&&!measureOnly;
    const body={setupId,stage:stageId,...(prepareSd?{delivery:'sd'}:{}),...(!measureOnly&&!mechanical?isolation:{}),...(!measureOnly&&cleaning?{cleanup,cleanupCamId:currentStage?.camId}:{}),thicknessMm:Number(thickness),profileId:profile?.id,fingerprint:profile?.fingerprint,acceptedPadTrim:!measureOnly&&reviewAccepted?{camId:stage.camId,reviewId:review.id}:undefined,confirmedThroughCut:through,confirmed:true,fixed_probe:true,columns:grid.columns,rows:grid.rows,edgeMidpoints:extraPoints,distance:referenceDistance,position:[...cnc.position],probe_settings_revision:limits.revision};
    const reuseNow=reuse&&!measureOnly;
    if(reuseNow)body.reuseMapId=surface.id;
    if(lowerAtStart)body.tool_change_id=toolPark.id;
    const count=mechanical?(extraPoints?8:4):grid.columns*grid.rows;
    const probeSequence=reuseNow?'mapa Z ze Ścieżek':`odniesienie${!measureOnly&&parkingProbe==='planned'?' + X0 Y0':''} + ${count} punktów Z`;
    const autoResume=!measureOnly&&!prepareSd&&stageId==='isolation'&&cnc.transport==='wifi'&&limits.tcp_auto_resume;
    const description=reuseNow?'Zostanie użyta zweryfikowana mapa Z ostatniego frezowania ścieżek. Sprawdź, czy frez i laminat są nadal zamocowane w tej samej pozycji.':`${!measureOnly&&reviewKey?`AKCEPTACJA ZWĘŻENIA PADÓW: ${review.removedAreaMm2.toFixed(3)} mm² projektowanej miedzi zostanie usunięte w czerwonych obszarach podglądu. Zmianie ulegną pady i ścieżki; parametry elektryczne oraz lutowalność mogą się zmienić.\n\n`:''}${titles[stageId]}${!measureOnly&&stageId==='isolation'?` · ${isolationPasses} przejazd${isolationPasses===2?`y · zakładka ${isolationOverlapPercent}%`:''}${toolWidth?` · pas ${isolationPasses===2?'do ':''}${nominalWidth.toFixed(3)} mm`:''}`:''}${outlineFeed&&!measureOnly?` · obrys frezem V ${probeNumber(outlineFeed)} mm/min`:''}${!cleaning&&depthPasses>1?` · ${depthPasses} przejścia w głąb`:''}${profile?` · ${profile.name}`:''}${measureOnly?'':` · laminat ${thickness} mm`}.\n\n${measureOnly?'Pomiar Z bez frezowania i bez wymagania gotowego CAM.':prepareSd?'Panel przygotuje przejazdy i zmierzy Z. Po pomiarze wróci do X/Y 0,0, 2 mm nad materiałem. Start pliku z karty wymaga osobnego potwierdzenia.':'Potwierdzasz zamontowane narzędzie i mocowanie. Panel przygotuje i sprawdzi przejazdy, zmierzy Z, a następnie automatycznie uruchomi wrzeciono i obróbkę. Jeśli nowy wynik wymaga zwężenia padów, przed ruchem pokaże podgląd do osobnej akceptacji.'}\nPomiar: ${probeSequence}${mechanical?' na nieobrobionej ramie miedzi':''}. Pierwszy pomiar pod bieżącym X=${cnc.position[0].toFixed(3)}, Y=${cnc.position[1].toFixed(3)}. Zjazd do styku: maks. ${probeNumber(referenceDistance)} mm${firstProbe?`, od Z=${firstProbe.start[2].toFixed(3)} do Z=${firstProbe.targetZ.toFixed(3)} mm`:''}. Posuw sondowania Z: ${limits.z_feed_mm_min} mm/min. Zjazdy w punktach: maks. ${probeNumber(gridDistance)} mm. Przejazdy XY: ${limits.xy_feed_mm_min} mm/min · wysokość ${probeNumber(limits.travel_clearance_mm)} mm. Sprawdź prześwit nad mocowaniami. Wyłącz wrzeciono przed pomiarem i ustaw narzędzie blisko nad miedzią. Sprawdź całe pole pomiaru i przewód sondy na obudowie wrzeciona. Pozostań przy wyłączniku.${stageId==='outline'&&!measureOnly?' Dla otworów montażowych użyj frezu skrawającego czołem.':''}${stageId==='drilling'?' Każda kolejna średnica wymaga wymiany wiertła i osobnego uruchomienia.':''}`;
    const scheduled=!measureOnly&&stageId==='isolation'?[
      ...cutPasses.map((row,i)=>`Ścieżki ${i+1} · ${formatPassSettings(row)}`),
      ...(profile?.outline_passes||[]).map((row,i)=>`Obrys ${i+1} · ${formatPassSettings(row)}`),
    ]:[];
    const summary=[
      ...(!measureOnly&&cleaning?[`Wyspy do usunięcia: ${stats.removed} · ${cleanup.passes} × ${cleanup.depthMm} mm · XY ${cleanup.feed} · Z ${cleanup.plunge} mm/min. Potwierdź ten sam frez i mocowanie PCB.`]:[]),
      `${titles[stageId]}${profile?` · ${profile.name}`:''} · ${probeSequence}`,
      ...(lowerAtStart?[`Panel najpierw opuści narzędzie o ${toolPark.dropMm} mm${reuseNow?'':', potem zmierzy Z'}. Sprawdź, czy pod końcówką jest ponad ${toolPark.dropMm} mm wolnej drogi.`]:[]),
      reuseNow?(prepareSd?'Bez ponownego pomiaru Z. Narzędzie ustawi się w X0 Y0 około 2 mm nad PCB. Start z SD potwierdzisz osobno.':'Panel uruchomi wrzeciono i rozpocznie obróbkę bez ponownego sondowania.'):measureOnly?'Pomiar Z bez frezowania.':prepareSd?'Panel zmierzy Z i zaparkuje w 0,0, 2 mm nad PCB. Start z SD potwierdzisz osobno.':
        'Po pomiarze Z panel uruchomi wrzeciono i rozpocznie obróbkę.',
      ...(!measureOnly&&!reuseNow&&parkingNote?[parkingNote]:[]),
      'Wyłącz wrzeciono. Sprawdź mocowanie, prześwit, styk i przewód sondy. Pozostań przy wyłączniku.',
      ...(!measureOnly&&!prepareSd&&stageId!=='outline'?['Po etapie narzędzie zaparkuje około 17 mm nad PCB. Sprawdź dostępny skok Z w górę.']:[]),
      ...(!measureOnly&&reviewKey?[`Potwierdzasz usunięcie ${review.removedAreaMm2.toFixed(3)} mm² miedzi z zaznaczonych padów i ścieżek.`]:[]),
      ...(autoResume?['Po powrocie Wi-Fi RPi może automatycznie wznowić frezowanie ścieżek.']:[]),
    ].join('\n\n');
    ask(measureOnly?'project_measure':'project_execute',{delivery:prepareSd?'sd':'stream',reuseMapId:body.reuseMapId,description:summary,details:description+(scheduled.length?`\n\n${scheduled.join('\n')}`:'')+
      (!measureOnly&&!prepareSd&&stageId!=='outline'?'\nPo obróbce narzędzie wróci z wyłączonym wrzecionem do punktu pierwszego pomiaru Z. Wybierz na ten punkt nienaruszoną miedź poza torem obróbki.':'')+
      (!measureOnly&&!reuseNow&&parkingNote?'\n'+parkingNote:'')+
      (!measureOnly&&millingTime?`\nSzacowany czas frezowania: ${millingTime}.`:'')+(autoResume?
      '\nPo utracie TCP panel może ponownie uruchomić wrzeciono i wznowić od potwierdzonego punktu. Pozostań przy maszynie.':''),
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
    : ({preparing:'Przygotowanie przejazdów',loading:'Przygotowanie narzędzia',probing:usingMap?'Sprawdzanie mapy Z ze Ścieżek':measuringPark?'Pomiar Z · parkowanie X0 Y0':cnc.z_probe?.attempt?.phase==='reference'?(stageId==='drilling'?'Szukanie zera Z':'Szukanie powierzchni Z przed mapą'):`Pomiar Z · ${cnc.z_probe?.completed||0}/${cnc.z_probe?.total||1}`,cutting:job.state==='paused'?'Etap wstrzymany':job.tool_returning?'Powrót do punktu wymiany':'Trwa obróbka',completed:'Etap wykonany',measured:'Pomiar Z zakończony · bez obróbki',ready:stats&&!stats.removed?'Brak wysp do usunięcia':reviewKey&&!reviewAccepted?'Sprawdź zwężenie padów':blocked?'Geometria zablokowana':canExecute?reuse?'Mapa Z ze Ścieżek':useSd?'Gotowe do pomiaru Z':'Gotowe do uruchomienia':'Przygotowanie stanowiska'}[phase]||'Etap zatrzymany');
  const missedPark=probeFailure?.attempt?.phase==='parking';
  const probeDetails=probeFailure&&<details class="probe-recovery" open><summary>Poprzedni pomiar Z: brak styku{probeFailure.code==='ALARM:5'?' (ALARM:5)':''}</summary><p>{missedPark?'Brak styku w punkcie parkowania X0 Y0. Pomiar siatki nie rozpoczął się.':probeFailure.reference?'Przerwano pomiar odniesienia Z. Frezowanie nie rozpoczęło się.':'Przerwano pomiar siatki. Mapa Z nie jest ważna.'}</p>{probeFailure.attempt&&<p class="probe-travel">Tamta próba: X={probeFailure.attempt.start[0].toFixed(3)}, Y={probeFailure.attempt.start[1].toFixed(3)} · Z {probeFailure.attempt.start[2].toFixed(3)} → {probeFailure.attempt.targetZ.toFixed(3)} mm · maks. {probeFailure.attempt.distanceMm.toFixed(2)} mm.</p>}<p>{missedPark?'Sprawdź, czy pod X0 Y0 jest ciągła miedź i czy działa sonda. Przed przesunięciem XY sprawdź prześwit narzędzia.':'Ustaw frez nad ciągłą miedzią, blisko powierzchni, i sprawdź obwód sondy. Odległość od miedzi musi być mniejsza niż dozwolony zjazd. Odczyt Z sam nie mierzy tej odległości.'}</p>{onMove&&<button type="button" class="text-button" disabled={controller.active.value||!!controller.pending.value} onClick={onMove}>Ustaw wysokość w Ruchu</button>}</details>;
  const toolNotes=<>
      {!millingTime&&!stage?.done&&<p class="project-hint">Czas obróbki pojawi się po przygotowaniu podglądu CAM.</p>}
      {cutPasses.map((row,index)=>{
        const corners=formatPassCorners(row);
        return corners&&<p key={index} class="project-hint">Przejazd {index+1} · {corners}</p>;
      })}
      {outlineFeed&&<p class="project-hint">Płytki obrys frezem V · {probeNumber(outlineFeed)} mm/min</p>}
      {depthPasses>1&&<p class="project-hint">{depthPasses} przejścia w głąb · do {probeNumber(profile.depth)} mm</p>}
  </>;
  const toolStep=stepFor('tool'),probeStep=stepFor('probe','tool-reference','settings');
  const geometryStep=stepFor('geometry','pads','mounting');
  const toolChoice=<div id="stage-field-tool" tabIndex={-1}>
    {toolStep&&<RequirementNote item={toolStep}/>}
    {profiles.length>1?<AppSelect id={`project-profile-${stageId}`} label="Narzędzie" value={profile?.id||''} disabled={controller.active.value||busy} onChange={onProfile} options={profiles.map(p=>({value:p.id,label:p.name}))}/>:<p class="project-tool">Narzędzie: <strong>{profile?.name||'Brak profilu'}</strong></p>}
    {toolStep&&<button type="button" class="text-button" onClick={()=>{setPage(null);onOpenProfiles();}}>Otwórz profile narzędzi</button>}
  </div>;
  const toolReturn=<>
      {stage?.operation&&stageId!=='isolation'&&<p class="project-hint">{stage.operation.title}{stageId==='drilling'?` · wiertło ${(stage.index||0)+1}/${stage.total}`:''}</p>}
      {!running&&current?.phase==='completed'&&toolPark?.id===current.id&&<p class="project-success">Zaparkowano do wymiany. Zaczekaj, aż wrzeciono się zatrzyma.</p>}
  </>;
  const firstProbeGuide=<>
    {parkingNote&&<p>{parkingNote}</p>}
    <p>{useSd?'Ustaw narzędzie nad ciągłą miedzią. Po pomiarze pozycja startowa jest 2 mm nad PCB. Po etapie panel parkuje w 0,0, około 17 mm nad PCB.':toolReference?`Punkt wymiany: X=${probeNumber(toolReference[0])}, Y=${probeNumber(toolReference[1])} mm.`:'Ustaw pierwszy pomiar nad nienaruszoną miedzią poza torem obróbki. Ten punkt będzie miejscem wymiany narzędzia.'}</p>
    {firstProbe&&<p class="probe-travel">X={firstProbe.start[0].toFixed(3)}, Y={firstProbe.start[1].toFixed(3)} · Z {firstProbe.start[2].toFixed(3)} → {firstProbe.targetZ.toFixed(3)} mm · F{firstProbe.feedMmMin}.</p>}
    <p>To zakres współrzędnych sterownika, a nie zmierzona wysokość nad miedzią. Limit zjazdu nie jest głębokością frezowania.</p>
  </>;
  const moveLink=onMove&&<button type="button" class="text-button" disabled={controller.active.value||!!controller.pending.value} onClick={onMove}>Przejdź do Ruchu</button>;
  const probeSetup=usingMap?<p id="stage-field-probe" class="project-hint" tabIndex={-1}>
    Mapa Z ze Ścieżek · {surface.columns} × {surface.rows} · bez ponownego pomiaru
  </p>:<div id="stage-field-probe" tabIndex={-1}>
      {stepFor('probe')&&<RequirementNote item={stepFor('probe')}/>}
      {stepFor('tool-reference')&&<div id="stage-field-tool-reference" tabIndex={-1}><RequirementNote item={stepFor('tool-reference')}/></div>}
      {!running&&(mobile?<div class="stage-section-line"><span>Pierwszy Z · maks. {probeNumber(referenceDistance)} mm</span>
        <FieldHelp id={`stage-${stageId}-reference`} label="Pierwszy pomiar Z">{firstProbeGuide}</FieldHelp></div>
        :<details class="project-reference"><summary>Pierwszy pomiar Z · maks. {probeNumber(referenceDistance)} mm</summary>{firstProbeGuide}{moveLink}</details>)}
      {!mechanical?<div class="project-grid-settings"><div class="grid-counts">{[['columns','Punkty X'],['rows','Punkty Y']].map(([key,label])=><AppSelect id={`project-grid-${key}`} label={label} value={String(grid[key])} disabled={controller.active.value||busy} options={Array.from({length:9},(_,i)=>({value:String(i+3),label:String(i+3)}))} onChange={v=>onGrid({...grid,[key]:Number(v)})}/>)}</div><small>{grid.columns*grid.rows} punktów{points[0]?.parking?' + X0 Y0':''}{plan&&!plan.error?` · rozstaw ${plan.spacingX.toFixed(1)} × ${plan.spacingY.toFixed(1)} mm`:''}</small></div>:<><p class="project-hint">{extraPoints?'8':'4'} punkty na ramie miedzi + odniesienie.</p>{stageId==='outline'&&<label class="profile-confirm-measurement"><input type="checkbox" checked={edgeMidpoints} disabled={controller.active.value||busy} onChange={event=>onEdgeMidpoints(event.currentTarget.checked)}/>Zmierz też środki krawędzi</label>}</>}
  </div>;
  const widthLabel=toolWidth?`Frez ${toolWidth.toFixed(3)} → pas ${isolationPasses===2?'do ':''}${nominalWidth.toFixed(3)} mm${isolationPasses===2?` · krok ${stepover.toFixed(3)} mm`:''}`:'';
  const isolationHelp=isolationPasses===2?'Drugi tor tylko na zewnątrz. W ciasnych miejscach poszerzenie jest ograniczone.':'Czerwone obszary pokazują ubytek miedzi.';
  const camSettings=cleaning?<CleanupSettings value={cleanup} disabled={controller.active.value||busy} update={onGrid} depth={profile?.depth}/>:stageId==='isolation'&&<div class="isolation-pass-settings">
      <AppSelect id="project-isolation-passes" label="Szerokość izolacji" value={String(isolationOverlapPercent)} disabled={controller.active.value||busy} onChange={v=>onIsolationOverlap(Number(v))} options={isolationChoices}/>
      <Overcut isolation={isolation} disabled={controller.active.value||busy} update={onGrid} report={currentStage?.report?.overcut}/>
      {!settingsMatch&&<p class="project-hint" role="status">Zmieniono ustawienia. Przygotuj nowy podgląd.</p>}
      {!mobile&&<p class="project-hint">{widthLabel&&`${widthLabel}. `}{isolationHelp}</p>}
  </div>;
  const padReview=reviewKey&&!running&&!candidate&&<div id="stage-field-pads" tabIndex={-1} class="pad-trim-review" role="region" aria-label="Akceptacja zwężenia padów"><strong>{!reviewAccepted&&<IconAlertCircleFilled size={17} aria-hidden="true"/>}Frez wejdzie w ciasne szczeliny</strong><p>Czerwone pola: usuwana część padów i ścieżek · {review.removedAreaMm2.toFixed(3)} mm². Podgląd pokazuje przewidywany wynik dla tego profilu.</p><label><input type="checkbox" checked={reviewAccepted} disabled={!previewMatches||controller.active.value||busy} onChange={e=>setAcceptedReview(e.currentTarget.checked?reviewKey:'')}/><span>Akceptuję zwężenie padów i ścieżek pokazane na czerwono.</span></label></div>;
  const drawing=stagePreview(stageId,visual,sourceGeometry,platedSlots);
  const slotNote=drawing?.slots?.length?` · otwory podłużne: ${drawing.slots.length}`:'';
  const preview=visual?<ToolpathPreview geometry={drawing} probePoints={stats?.removed&&!showGrid&&!running?[]:points} findings={currentStage?.report?.checks?.findings||[]} recoveryPoint={recovery?.point} showDatum probeReadingsHistorical={historical} mobile={mobile} compactLabel={`${titles[stageId]} · ${box[2]-box[0]} × ${box[3]-box[1]} mm · ${points.length} punktów Z + odniesienie${geometry&&currentStage?' · przejazdy CAM':' · layout PCB'}${slotNote}`}/>:<p class="preview-placeholder">{sourceError||'Wczytywanie layoutu PCB…'}</p>;
  const measure=<button type="button" class={mobile?'mobile-stage-measure':'text-button'} disabled={!canMeasure} aria-label="Tylko pomiar Z"
    aria-describedby={!canMeasure?'project-measure-readiness':undefined}
    title={readiness.measure.map(item=>item.text).join('\n')||'Pomiar Z bez frezowania'} onClick={()=>execute(true)}>
    {mobile?<><IconFocus2 size={18} aria-hidden="true"/>{useSd?'Tylko Z':'Zmierz Z'}</>:'Tylko pomiar Z'}
  </button>;
  const preparePreview=!running&&!candidate&&(problem||!settingsMatch||stage?.stale||!stage||stage.profile?.fingerprint!==profile?.fingerprint)&&
    <button type="button" class="text-button" disabled={controller.active.value||busy||!readyStock||!profile||!capability?.available||!!profileError||mountingRequired}
      onClick={prepare}>{problem||!settingsMatch||stage?.stale?'Ponów przygotowanie':'Przygotuj podgląd'}</button>;
  const reloadPreview=previewError&&<button type="button" class="text-button" onClick={()=>setPreviewRevision(value=>value+1)}>Wczytaj podgląd ponownie</button>;
  const geometryActions=<div id="stage-field-geometry" tabIndex={-1}>
    <OptimizationSummary comparison={comparison}/>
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
  const stageNotes=<>
      {!running&&!candidate&&!reuse&&<div class="stage-secondary">{measure}</div>}
      {geometryActions}
      {through&&<p class="project-hint">Cięcie na wylot · mocowanie potwierdzone.</p>}
  </>;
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
        title={readiness.execute.map(item=>item.text).join('\n')||(reuse?'Użyj mapy Z ze Ścieżek':useSd?'Przygotuj przejazdy i zmierz Z':'Rozpocznij pomiar Z i obróbkę')} disabled={!canExecute} onClick={()=>execute()}>{useSd?<IconFocus2 size={18}/>:<IconPlayerPlay size={18}/>} {projectActionLabel(delivery,reuse)}</button>;
  const detailStatus=error||problem?'Sprawdź geometrię':probeFailure?'Poprzedni pomiar Z':undefined;
  const reviewPending=!!(reviewKey&&!reviewAccepted&&!running);
  const stageEntries=mobile?[
    {id:'tool',title:'Narzędzie',label:'Narzędzie i przejazdy',icon:IconTool,alert:!!toolStep,value:toolStep?.label||profile?.name||'Brak profilu',
      content:<>{toolChoice}{toolReturn}{stageId==='isolation'&&<div class="stage-section-line">
        <span>{millingTime?`Czas frezowania · ${millingTime}`:'Parametry przejazdów'}</span>
        <FieldHelp id="stage-pass-guide" label="Parametry przejazdów">{toolNotes}</FieldHelp>
      </div>}</>},
    {id:'probe',title:'Pomiar Z',label:'Pomiar Z i siatka',icon:IconFocus2,alert:!!probeStep,
      value:probeStep?.label||(usingMap?'Mapa ze Ścieżek':probeFailure?'Poprzednio: brak styku':!mechanical?`${grid.columns} × ${grid.rows}${points[0]?.parking?' + X0 Y0':' punktów'}`:`${extraPoints?8:4} punkty na ramie`),
      content:<>{probeStep?.target==='settings'&&<button type="button" class="text-button" onClick={()=>openRequirement(probeStep)}>Otwórz ustawienia sondowania</button>}{probeSetup}{!running&&moveLink}{probeDetails}<ProbeDeltaReadings probePoints={points} historical={historical}/></>},
    {id:'geometry',title:cleaning?'Ustawienia czyszczenia':'Geometria i mocowanie',label:cleaning?'Ustawienia czyszczenia':'Geometria i mocowanie',icon:IconLayersIntersect,alert:!!geometryStep,
      value:geometryStep?.label||(stageId==='isolation'?(isolationPasses===2?'Dwa tory izolacji':'Jeden tor izolacji'):null),
      content:<>{camSettings}{mountingControl}{geometryActions}
        <Disclosure title={geometry&&currentStage?'Podgląd przejazdów CAM':'Podgląd płytki'} className="stage-geometry-disclosure"
          open={reviewPending}>{preview}</Disclosure>
        {padReview}
        {stageId==='isolation'&&<Disclosure title="Wymiary izolacji" className="stage-geometry-disclosure">
          {widthLabel&&<p>{widthLabel}</p>}<p>{isolationHelp}</p>
        </Disclosure>}
      </>},
    {id:'requirements',title:'Przed startem',content:items.length?
      <StageReadinessList items={items} onSelect={openRequirement} expanded hasDiagnostic={hasDiagnostic}/>:
      <p class="project-hint" role="status">Wszystkie warunki spełnione.</p>},
  ]:null;
  const completed=phase==='probing'?cnc.z_probe?.completed||0:job.acknowledged||0;
  const total=phase==='probing'?cnc.z_probe?.total||0:job.total||0;
  const duration=millingTime&&!(running&&current.measureOnly)&&<div class={`stage-duration${remaining?' with-remaining':''}`}>
    <div><span>Obróbka</span> <strong>≈ {millingTime}</strong></div>
    {remaining&&<div><span>Pozostało</span> <strong>≈ {remaining}</strong></div>}
    <FieldHelp id={`stage-${stageId}-duration`} label="Czas obróbki">
      <p>Szacunek dla bieżącego narzędzia obejmuje przejazdy i skrawanie. Pomiar Z, wgrywanie plików i oczekiwanie na operatora wydłużą pracę.</p>
      {useSd&&<p>Po pomiarze Z czas obejmuje wszystkie pliki SD tego etapu. Pozostały czas zależy od odczytu pliku i długości ruchów. Sterownik może czytać polecenia z wyprzedzeniem.</p>}
    </FieldHelp>
  </div>;
  const progress=sdActive?<div class="sd-stage-progress">
    <small>SD · przejazdy {sd.finished}/{sd.total}{sd.phase==='running'&&liveSd&&Number.isFinite(sd.percentRead)?` · odczyt pliku ${Math.round(sd.percentRead)}%`:''}</small>
    {groupedSd&&<small>{sdPassLabel} w jednym pliku</small>}
    <progress max={sd.total||1} value={sd.finished} aria-label="Ukończone przejazdy z karty SD"/>
  </div>:<progress max={total||1} value={completed} aria-label="Postęp etapu"/>;
  return <section class={`project-operation stage-workspace${running?' operation-running':''}`} aria-label="Przygotowanie i wykonanie etapu">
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
      {cleaning&&!running&&!candidate&&<div class="cleanup-note" role="status">
        {stats?<><strong>{stats.removed?`Turkusowe wyspy · ${stats.removed} · ${stats.areaMm2.toLocaleString('pl-PL',{maximumFractionDigits:4})} mm²`:'Brak wysp do usunięcia'}</strong>
          {!!stats.skipped&&<span>Pominięto {stats.skipped} ze względu na odstęp frezu. </span>}</>:
          <span>{capability?.available?'Opcjonalnie usuń izolowane paski i wyspy tym samym frezem. ':capability?.reason}</span>}
        {mobile&&<button type="button" class="text-button" onClick={()=>setPage({id:'geometry'})}>Ustawienia czyszczenia</button>}
        {!!stats?.removed&&<button type="button" class="text-button" onClick={()=>setShowGrid(v=>!v)}>{showGrid?'Pokaż wyspy':'Pokaż punkty Z'}</button>}
        {reusable&&<label class="profile-confirm-measurement"><input type="checkbox" checked={reuse} disabled={controller.active.value||busy} onChange={e=>setAcceptedMap(e.currentTarget.checked?surface.id:null)}/>Użyj mapy Z ze Ścieżek. Frez i mocowanie PCB pozostały bez zmian.</label>}
        <button type="button" class="text-button" disabled={controller.active.value||busy} onClick={skipCleaning}>{currentStage?.done?'Dalej':'Pomiń czyszczenie'}</button>
      </div>}
      {mobile?<StageDetailsSheet visible={visible} summary={detailStatus} entries={stageEntries} page={page}
        onOpen={()=>setPage({id:'overview'})} onClose={()=>setPage(null)}
        onSelect={id=>setPage({id,back:'overview'})}
        onBack={()=>setPage({id:page?.back||'overview'})}/>:<>{toolNotes}{toolChoice}{toolReturn}{probeSetup}{camSettings}{mountingControl}{padReview}</>}
      {!canMeasure&&<span hidden id="project-measure-readiness">{readiness.measure.map(item=>item.text).join(' ')}</span>}
      <StageReadiness items={items} onSelect={openRequirement} onAll={mobile?()=>setPage({id:'requirements'}):undefined} hasDiagnostic={hasDiagnostic}/>
      {(mobile||!running)&&(mobile&&hasDiagnostic?<div class="mobile-stage-buttons">{measure}{primary}</div>:primary)}
      {mobile&&running&&!sdActive&&<ParkedPass controller={controller} job={job}/>}
      {!mobile&&stageNotes}
    </div>}</div>
  </section>;
}

function RequirementNote({item}) {
  return <div class="stage-requirement-note">
    <span class="project-field-warning"><IconAlertCircleFilled size={17} aria-hidden="true"/>{item.label}</span>
    {item.reasons.map(reason=><p class="project-hint" key={reason}>{reason}</p>)}
  </div>;
}
