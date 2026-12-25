import {useContext, useEffect, useState} from 'preact/hooks';
import {IconArrowLeft, IconChevronDown, IconChevronRight, IconPencil, IconPlus} from '@tabler/icons-preact';
import {ParkedPass, ProfileSettings, defaultProfile, formatPassSettings, grooveMm} from './Profiles.jsx';
import {AppSelect} from './AppSelect.jsx';
import {probeDistanceLimit,probeNumber,probeSettings} from './probe-settings.js';
import {toolDiameter} from './service-geometry.js';
import {formatMillingTime,millingSeconds} from './milling-time.js';
import {ProfileDeleteButton,ProfileNavigation,ProfilePageRow} from './ProfileNavigation.jsx';
import {SavedCalibration,ProfileMeasurements} from './GrooveCalibration.jsx';
import {FieldHelp} from './FieldHelp.jsx';
import './profile-test.css';

const size = value => Number(value).toLocaleString('pl-PL',{maximumFractionDigits:2});
const activeStates = ['running','draining','paused','pausing','resuming'];
const cycleLabels = {probing:'Pomiar Z',cutting:'Frezowanie wzoru',completed:'Test zakończony',failed:'Test przerwany błędem',stopped:'Test zatrzymany'};
const overlapChoices = [25,50,75].map(value=>({value:String(value),label:`${value}%`}));

function TestPreview({plan,map,origin,compact=false}) {
  const scale=200/plan.height;
  const left=34;
  const top=28;
  const bottom=top+plan.height*scale;
  const x=value=>left+value*scale;
  const y=value=>bottom-value*scale;
  const right=x(plan.width), midX=(left+right)/2, midY=(top+bottom)/2;
  const points=list=>list.map(([a,b])=>`${x(a)},${y(b)}`).join(' ');
  const labelY=orientation=>orientation==='vertical'?bottom+15:y(Math.min(...plan.shapes
    .filter(shape=>shape.orientation===orientation).map(shape=>shape.copper[0][1]))-plan.total_mm)+13;
  return <figure class="profile-test-preview"><figcaption><strong>Wzór testowy</strong><span>{map?.samples?.length||0} / 9 punktów Z</span></figcaption>
    <svg viewBox={`0 0 ${right+27} ${bottom+21}`} role="img" aria-label={`Dwa paski poziome i dwa pionowe o szerokościach 0,3 i 0,5 mm oraz siatka Z 3 × 3${plan.outline?', z kwadratowym obrysem testowym':''}.`}>
      <rect x={left} y={top} width={plan.width*scale} height={plan.height*scale} fill="#faf7f1" stroke="#bdb29e"/>
      <path d={`M${midX} ${top}V${bottom} M${left} ${midY}H${right}`} fill="none" stroke="#bdb29e" stroke-dasharray="3 4"/>
      <path d={`M${left} 14H${midX-25} M${midX+25} 14H${right} M${left} 10V18 M${right} 10V18 M19 ${top}V${midY-25} M19 ${midY+25}V${bottom} M15 ${top}H23 M15 ${bottom}H23`} fill="none" stroke="#53616d"/>
      <text x={midX} y="18" text-anchor="middle">{size(plan.width)} mm</text>
      <text x="23" y={midY} transform={`rotate(-90 23 ${midY})`} text-anchor="middle">{size(plan.height)} mm</text>
      {plan.outline&&<polygon class="test-outline" points={points(plan.outline)} fill="none"
        stroke="#bcb6ad" stroke-width={(plan.outline_diameter_mm??plan.diameter)*scale} stroke-linejoin="round"/>}
      {plan.shapes.map((shape,index)=><g key={index}>
        {[...shape.paths].reverse().map((path,lane)=><polygon key={lane} points={points(path)} fill="none" stroke="#ddd9d3" stroke-width={plan.diameter*scale} stroke-linejoin="round"/>)}
        <polygon points={points(shape.copper)} fill="#ce7836"/>
        {shape.paths?.[1]&&<polygon points={points(shape.paths[1])} fill="none" stroke="#9b5a1d" stroke-width="1.2" stroke-dasharray="4 3"/>}
        <text x={x((shape.copper[0][0]+shape.copper[2][0])/2)}
          y={labelY(shape.orientation)} text-anchor="middle">{size(shape.width)} mm</text>
      </g>)}
      {[0,1,2].flatMap(row=>[0,1,2].map(column=>{
        const a=column*plan.width/2,b=row*plan.height/2;
        const sample=map?.samples?.find(point=>Math.abs(point.x-(origin?.[0]+a))<.001&&Math.abs(point.y-(origin?.[1]+b))<.001);
        return <g key={`${row}-${column}`}><circle cx={x(a)} cy={y(b)} r="3" fill={sample?'#287b5c':'#fff'} stroke="#53616d"/>
          {sample&&<text x={x(a)} y={y(b)+(row===1?-6:14)} text-anchor="middle">{`${sample.z>=0?'+':''}${sample.z.toFixed(3)}`}</text>}</g>;
      }))}
    </svg>
    {!compact&&<div class="profile-test-legend">
      <small><i class="copper-key" aria-hidden="true"/>Pasek miedzi</small>
      <small><i class="groove-key" aria-hidden="true"/>Rowek</small>
      {plan.outline&&<small><i class="outline-key" aria-hidden="true"/>Obrys testowy</small>}
      <small><i class="probe-key" aria-hidden="true"/>Punkt Z</small>
    </div>}
  </figure>;
}

function ProfileStep({number,title,summary,open,disabled,onToggle,children}) {
  const Icon=open?IconChevronDown:IconChevronRight;
  return <section class={`profile-step ${open?'is-open':''}`}>
    <h3><button id={`profile-step-${number}`} type="button" aria-expanded={open} aria-controls={`profile-stage-${number}`} disabled={disabled} onClick={onToggle}>
      <Icon size={18} aria-hidden="true"/><span class="profile-step-number">{String(number).padStart(2,'0')}</span><span>{title}</span><small>{summary}</small>
    </button></h3>
    <div id={`profile-stage-${number}`} class="profile-step-body" hidden={!open} role="region" aria-labelledby={`profile-step-${number}`}>{open&&children}</div>
  </section>;
}

const savedCalibration=profile=>profile.observations?.findLast(row=>
  ['profile_test','manual_calibration'].includes(row.mode)&&(row.calibration_method||row.groove_measurement));

export function ProfilePanel({controller,cnc,ask}) {
  const nav=useContext(ProfileNavigation);
  const [editor,setEditor]=useState(null);
  const store=cnc.calibration_profiles;
  const selected=store?.selected||defaultProfile;
  const profiles=store?.profiles||[defaultProfile];
  const creating=editor?.id===null;
  const profile=creating?defaultProfile:profiles.find(item=>item.id===editor?.id);
  const locked=!controller.known.value||!!store?.error||controller.active.value||!!controller.pending.value||
    (cnc.connected&&!controller.manualReady.value);

  async function edit(item){
    if(item&&item.id!==selected.id&&!await controller.send({action:'profile_select',profile_id:item.id}))return;
    setEditor({id:item?.id??null});
    nav?.open('vbit-edit',item?.name||'Nowy profil');
  }
  function close(){
    setEditor(null);
    nav?.setDirty(false);
    nav?.home();
  }
  useEffect(()=>{
    if(editor&&!profile&&store&&!store.error)close();
  },[editor,profile,store?.error]);
  if(profile&&(!nav||nav.screen.id!=='isolation'))return <ProfileEditor
    key={editor.id??'new'} controller={controller} cnc={cnc} ask={ask} profile={profile} creating={creating} onClose={close}/>;

  const summary=profile=>[
    `${size(profile.conditions.angle)}° · końcówka ${grooveMm(profile.conditions.tip)} mm`,
    (profile.cut_passes?.length??profile.depth_passes??1)===1?'1 przejazd':(profile.cut_passes?.length??profile.depth_passes)+' przejazdy',
    profile.draft?'Szkic':null,
    profile.id===selected.id?'Wybrany':null,
  ].filter(Boolean).join(' · ');
  const error=store?.error||controller.profileError.value;
  return <section class="process-profiles">
    <div class="process-heading"><h2>Profile</h2>
      <button id="profile-new" type="button" disabled={locked} onClick={()=>edit(null)}>
        <IconPlus size={17} aria-hidden="true"/>Nowy profil
      </button>
    </div>
    <div class={nav?'profile-row-group':'process-list'}>{profiles.map(item=>nav
      ?<ProfilePageRow key={item.id} label={item.name} summary={summary(item)}
        disabled={locked&&item.id!==selected.id} onClick={()=>edit(item)}/>
      :<button type="button" key={item.id} disabled={locked&&item.id!==selected.id} onClick={()=>edit(item)}>
        <span><strong>{item.name}</strong><small>{summary(item)}</small></span><IconPencil size={17} aria-hidden="true"/>
      </button>)}</div>
    {error&&<p role="alert">{error}</p>}
  </section>;
}

function ProfileEditor({controller,cnc,ask,profile:selected,creating,onClose}) {
  const nav=useContext(ProfileNavigation);
  const limits=probeSettings(cnc);
  const store=cnc.calibration_profiles;
  const service=cnc.calibration||{};
  const [step,setStep]=useState(1);
  const [dirty,setDirty]=useState(false),[reset,setReset]=useState(0);
  const [passes,setPasses]=useState(1),[overlap,setOverlap]=useState(50);
  const [outlineEnabled,setOutlineEnabled]=useState(true);
  const matches=service.mode==='profile_test'&&service.profile_identity?.id===selected.id&&service.profile_identity?.fingerprint===selected.fingerprint;
  const cycle=matches?service.cycle:null;
  const cycleActive=!!cycle?.active;
  const map=matches&&(service.map?.active||cycle)?service.map:null;
  const busy=cycleActive||controller.active.value||!!controller.pending.value;
  const locked=!controller.known.value||!!store?.error||busy||(cnc.connected&&!controller.manualReady.value);
  const settingsPinned=creating||dirty;
  const base=cnc.profile_test_plan;
  const baseMatches=base?.profile_fingerprint===selected.fingerprint;
  const plan=baseMatches?(passes===1?base:base.variants?.[String(overlap)]):base?.error?base:null;
  const trial=(store?.trials||[]).findLast(row=>row.state==='completed'&&row.mode==='profile_test'&&row.profile?.id===selected.id&&row.profile?.fingerprint===selected.fingerprint&&Number.isFinite(row.geometry?.step_mm));
  const observation=savedCalibration(selected);
  const completed=trial||(observation?.mode==='profile_test'?observation:null);
  const isSelected=selected.id===store?.selected?.id;
  const applied=!!selected.model&&(!isSelected||store?.calibration_applicable!==false);
  const diameter=baseMatches&&!base.error?base.diameter:!Number.isFinite(selected.depth)?null:
    applied?selected.model.intercept_mm+selected.model.slope*selected.depth:
    toolDiameter(selected.conditions.tip,selected.conditions.angle,selected.depth);
  const canProbe=isSelected&&controller.manualReady.value&&!locked&&!cnc.probe_settings?.error&&plan&&!plan.error&&cnc.probe_triggered===false&&Array.isArray(cnc.position);
  useEffect(()=>{
    if(!cycleActive&&cycle?.phase==='completed'&&trial&&!settingsPinned){
      if(nav?.screen.id==='test')nav.open('calibration','Kalibracja');
      else if(!nav&&step===2)setStep(3);
    }
  },[cycleActive,cycle?.phase,trial?.trial_id]);
  useEffect(()=>{setPasses(1);setOverlap(50);setOutlineEnabled(true);},[selected.id]);
  useEffect(()=>{
    nav?.setDirty(creating||dirty);
    return ()=>nav?.setDirty(false);
  },[nav?.setDirty,creating,dirty]);
  function cancel(){
    if(creating){onClose();return;}
    setDirty(false);setReset(value=>value+1);setStep(1);nav?.home(2);
  }
  function choose(next){setStep(step===next?0:next);}
  const waitReason=cnc.preview?'Test frezu i kalibracja wymagają stanowiska CNC.':!isSelected?'Otwórz ponownie ten profil z listy przed testem.':cnc.probe_settings?.error?'Zapisz poprawne ustawienia sondowania przed testem.':!cnc.connected?'Połącz CNC przy stanowisku.':cnc.probe_triggered!==false?'Przed testem sonda musi być rozwarta.':!controller.manualReady.value?'Test wymaga aktualnej pozycji i bezczynnej frezarki.':'';
  const activePlan=cycleActive&&service.settings?.passes===2?base?.variants?.[String(service.settings.overlap_percent)]:cycleActive?base:plan;
  const showOutline=cycleActive?service.settings?.outline_enabled!==false:outlineEnabled;
  const probePlan=activePlan&&!showOutline?{...activePlan,outline:null}:activePlan;
  const millingTime=formatMillingTime(millingSeconds(
    activePlan?.milling_motion?.[showOutline?'with_outline':'without_outline'],limits,cnc.info,
    {approach:.5,startXY:activePlan?[activePlan.width,activePlan.height]:undefined}));
  const passSummary=(count,percent)=>count===2?`2 przejazdy · ${percent}%`:'1 przejazd';
  const interrupted=['failed','stopped'].includes(cycle?.phase);
  const testSummary=cycleActive||interrupted?cycleLabels[cycle.phase]:
    completed?.geometry?`Wykonany · ${passSummary(completed.geometry.passes,completed.geometry.overlap_percent)}`:
    !plan||plan.error?'Nie wykonano':passSummary(passes,overlap)+' · do wykonania';
  const calibrationSummary=creating?'Nowy profil':!store?.selected||store.error?'Brak odczytu':
    Number.isFinite(diameter)?`${grooveMm(diameter)} mm · ${applied?'zapisana kalibracja':'geometria frezu'}`:
    'Ustaw głębokość profilu';
  const calibrationStatus=creating?'Po zapisaniu profilu':!store?.selected||store.error?'Brak odczytu':
    !Number.isFinite(diameter)?'Ustaw głębokość profilu':`Rowek ${grooveMm(diameter)} mm${applied?'':' · z geometrii'}`;
  const deleteButton=!creating&&selected.id!=='default'&&<ProfileDeleteButton disabled={locked||dirty}
    onClick={()=>ask('profile_delete',{profile_id:selected.id,profile_fingerprint:selected.fingerprint,name:selected.name})}/>;
  const settings=<ProfileSettings key={`${selected.fingerprint}-${creating}-${reset}`} controller={controller} profile={selected} creating={creating}
    locked={locked} deleteButton={deleteButton} onDirty={setDirty} onCancel={cancel} onSaved={()=>{if(selected.id==='default'&&!creating)setStep(2);else onClose();}}
    testSummary={(!completed&&!cycleActive&&!interrupted)?'Nie wykonano':testSummary}
    calibrationSummary={calibrationStatus} cycleActive={cycleActive}/>;
  const testEstimate=probePlan&&!probePlan.error&&<div class="profile-test-estimate">
    {millingTime&&<small><strong>Szacowany czas frezowania: {millingTime}</strong> · bez sondowania Z i oczekiwania</small>}
    <strong>Rowek: {grooveMm(probePlan.diameter)} mm{probePlan.passes===2?` → ok. ${grooveMm(probePlan.total_mm)} mm`:''}</strong>
    <small>{probePlan.diameter_source==='calibrated'?'Z modelu kalibracji':'Z geometrii frezu'} · głębokość {size(probePlan.settings.depth)} mm</small>
    {probePlan.cut_passes?.map((row,index)=><small key={index}>Ścieżki {index+1} · {formatPassSettings(row)}</small>)}
    <small>Wejście Z {size(probePlan.settings.plunge)} mm/min</small>
    {probePlan.outline&&probePlan.outline_passes?.map((row,index)=><small key={index}>Obrys {index+1} · {formatPassSettings(row)}</small>)}
    <small>Przejazd nad materiałem {size(limits.xy_feed_mm_min)} mm/min · prześwit {probeNumber(limits.travel_clearance_mm)} mm</small>
    {probePlan.passes===2&&<small>Odstęp torów: {grooveMm(probePlan.step_mm)} mm. Drugi tor na zewnątrz.</small>}
  </div>;
  const testInstructions=<p class="service-hint">Ustaw frez nad świeżą miedzią. Szukanie zera Z do {probeNumber(limits.max_descent_mm)} mm. Sondowanie punktu siatki do {probeNumber(probeDistanceLimit(cnc,1.4))} mm. Poprowadź przewód sondy poza polem ruchu. Zero X/Y projektu pozostaje zachowane.</p>;
  const testLead=<p class="profile-test-lead"><strong>Zero Z → mapa 3 × 3 → frezowanie</strong><span>Bieżące X/Y to zero testu</span></p>;
  const test=<div class={nav?'profile-test-mobile':undefined}>
      {nav?<div class="profile-test-summary">
        <strong>Pole testu 5 × 5 mm</strong>
        <FieldHelp id="profile-test-guide" label="Przebieg i parametry testu">
          {testLead}{testEstimate}{testInstructions}
          <p>Na podglądzie miedź jest pomarańczowa, a jasne punkty oznaczają miejsca pomiaru Z.</p>
        </FieldHelp>
      </div>:testLead}
      <div class="profile-test-grid">
        {probePlan&&!probePlan.error?<TestPreview plan={probePlan} map={cycleActive?map:null} origin={service.origin} compact={!!nav}/>:<p class="field-error" role="status">{probePlan?.error||'Oczekiwanie na plan testu.'}</p>}
        <div class="profile-test-controls">
          <div class="profile-test-options">
            <fieldset class="profile-fieldset"><legend>Tory XY</legend><div class="profile-pass-buttons">{[1,2].map(value=><button key={value} type="button" aria-pressed={passes===value} disabled={busy} onClick={()=>setPasses(value)}>{value}</button>)}</div></fieldset>
            {passes===2&&<AppSelect id="profile-test-overlap" label="Zakładka" options={overlapChoices} value={String(overlap)} disabled={busy} onChange={value=>setOverlap(Number(value))}/>}
          </div>
          <label class="profile-confirm-measurement">
            <input id="profile-test-outline" type="checkbox" checked={showOutline} disabled={busy}
              onChange={event=>setOutlineEnabled(event.currentTarget.checked)}/>Frezuj obrys
          </label>
          {!nav&&testEstimate}
          {cycle&&<p role="status">{cycleLabels[cycle.phase]}{cycle.phase==='probing'?` · ${map?.samples?.length||0}/9 punktów`:''}</p>}
          {cycle?.error&&<p class="field-error" role="alert">{cycle.error}</p>}
          {!busy&&waitReason&&<p class="service-hint" role="status">{waitReason}</p>}
          {cycleActive&&activeStates.includes(service.job?.state)&&<progress max={service.job.total||1} value={service.job.acknowledged||0} aria-label="Postęp frezowania wzoru"/>}
          {matches&&<ParkedPass controller={controller} job={service.job}/>}
          <div class="button-row profile-actions">
            {cycleActive?<button class="stop" type="button" onClick={()=>controller.send({action:controller.probing.value?'probe_stop':'job_stop'},true)}>Stop testu</button>:
              <button id="profile-test-start" class="primary" type="button" disabled={!canProbe} onClick={()=>ask('profile_test_start',{
                ...plan.settings,profile_id:selected.id,profile_fingerprint:selected.fingerprint,session:service.session||null,position:[...cnc.position],fixed_probe:true,
                passes,overlap_percent:passes===2?overlap:0,outline_enabled:outlineEnabled,
                cut_plan:plan.cut_passes,outline_plan:outlineEnabled?plan.outline_passes:[],millingTime})}>Uruchom test</button>}
          </div>
        </div>
      </div>
      {!nav&&testInstructions}
  </div>;
  const calibration=<>
      {creating?<p class="service-hint">Zapisz ustawienia nowego profilu, aby dodać pomiar.</p>:
        !store?.selected||store.error?<p class="service-hint">{store?.error||'Oczekiwanie na dane profilu.'}</p>:<>
          {!controller.known.value&&<p class="service-hint">Ostatni odczyt. Panel jest niedostępny.</p>}
          <SavedCalibration profile={selected} observation={observation} diameter={diameter} applied={applied} locked={locked||dirty}
            clear={()=>ask('profile_update',{source:'clear_calibration',profile_id:selected.id,
              profile_fingerprint:selected.fingerprint,name:selected.name})}/>
          {selected.id==='default'?<p class="service-hint">Aby zapisać pomiar, utwórz własny profil.</p>:
            !Number.isFinite(selected.depth)?<p class="service-hint">Zapisz stałą głębokość w ustawieniach profilu.</p>:<>
            {busy?<p class="service-hint">Możesz wpisać pomiar. Zapis będzie dostępny po zakończeniu pracy frezarki.</p>:
              dirty?<p class="service-hint">Aby zapisać pomiar, zapisz lub anuluj zmiany w ustawieniach.</p>:null}
            <ProfileMeasurements key={`${selected.fingerprint}:${trial?.trial_id??""}`} overlapChoices={overlapChoices} trial={trial} profile={selected} controller={controller}
              locked={locked||dirty} diameter={diameter} testSettings={matches?service.settings:null}/>
          </>}
        </>}
  </>;
  if(nav)return <section class="profile-workflow profile-screen-content">
    {settings}
    {nav.screen.id==='test'&&test}
    {nav.screen.id==='calibration'&&calibration}
  </section>;
  return <section class="service-panel profile-panel profile-workflow">
    <header class="profile-workflow-heading">
      <h2>{creating?'Nowy profil':selected.name}</h2>
      <div class="profile-editor-actions">
        <button type="button" disabled={dirty} onClick={onClose}><IconArrowLeft size={17} aria-hidden="true"/>Lista profili</button>
      </div>
    </header>
    <ProfileStep number={1} title="Ustawienia" open={settingsPinned||(!cycleActive&&step===1)} disabled={cycleActive||settingsPinned} onToggle={()=>choose(1)}
      summary={creating?'Nowy profil · wprowadzanie danych':dirty?'Niezapisane zmiany':`Zapisane · ${selected.name}`}>
      {settings}
    </ProfileStep>
    <ProfileStep number={2} title="Test" open={cycleActive||step===2} disabled={creating||dirty||cycleActive} onToggle={()=>choose(2)}
      summary={testSummary}>{test}</ProfileStep>
    <ProfileStep number={3} title="Kalibracja" open={step===3} onToggle={()=>choose(3)} summary={calibrationSummary}>{calibration}</ProfileStep>
  </section>;
}
