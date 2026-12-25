import {useContext,useRef,useState} from 'preact/hooks';
import {IconAngle,IconChevronDown,IconDownload,IconFocus2,IconGauge,IconPlus,IconScanPosition,IconTrash} from '@tabler/icons-preact';
import {ParameterField} from './ParameterField.jsx';
import {AppSelect} from './AppSelect.jsx';
import {Disclosure} from './FieldHelp.jsx';
import {profileBraking} from './pass-motion.js';
import {grooveDepth,nominalGrooveWidth} from './service-geometry.js';
import {PassFields} from './PassFields.jsx';
import {angles,changeSpinUp,delays,firstPass,plunges,tips} from './profile-motion.js';
import {probeNumber,probeSettings} from './probe-settings.js';
import {ProfileFormActions,ProfileNameField,ProfileNavigation,ProfilePageRow} from './ProfileNavigation.jsx';
import './profiles.css';

export const defaultProfile={id:'default',name:'Domyślny',model:null,fingerprint:'default',depth:.05,conditions:{tip:.1,angle:30,feed:100,plunge:20,power:300}};
export const grooveMm=value=>Number(value).toLocaleString('pl-PL',{minimumFractionDigits:2,maximumFractionDigits:2});

export function ProfileBar({controller,cnc}) {
  const store=cnc.calibration_profiles;
  const selected=store?.selected||defaultProfile;
  const ready=controller.known.value&&!controller.active.value&&!controller.pending.value&&!store?.error&&(!cnc.connected||controller.manualReady.value);
  const operation=cnc.job?.pcb_flow;
  if(operation && operation.kind!=='isolation')return <div class="profile-bar"><strong>{operation.title}</strong><span>Głębokość −{operation.depthMm} mm · parametry zlecenia CAM</span>{selected.id!=='default'&&<span role="alert">Profil jest inny — wczytaj etap ponownie.</span>}</div>;
  const profiles=(store?.profiles||[defaultProfile]).filter(profile=>!profile.draft);
  return <div class="profile-bar"><AppSelect id="active-profile" label="Profil pliku NC" value={selected.draft?'':selected.id} disabled={!store||!ready} onChange={id=>controller.send({action:'profile_select',profile_id:id})} options={profiles.map(profile=>({value:profile.id,label:profile.name}))}/>
    {selected.draft&&<span role="status">Wybierz gotowy profil do pliku NC.</span>}</div>;
}

function exportProfile(profile) {
  const url=URL.createObjectURL(new Blob([JSON.stringify({version:1,profile},null,2)],{type:'application/json'}));
  const link=document.createElement('a');link.href=url;link.download=`bark-beetle-profile-${profile.id}.json`;link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}

const fields=[
  ['tip','Końcówka frezu · mm',tips,.01,.5,.01,'Szerokość czubka frezu V z oznaczenia narzędzia.'],
  ['angle','Kąt frezu · °',angles,10,90,1,'Pełny kąt ostrza.'],
  ['plunge','Posuw zagłębiania · mm/min',plunges,1,100,1,'Dotyczy wyłącznie przejazdów z ustawieniami stanowiska.'],
];
const defaultCornerDistance=.5;
const inheritedMotion={value:'',label:'Z ustawień sterownika'};
const accelerationChoices=[inheritedMotion,...Array.from({length:10},(_,i)=>({value:i+1,label:String(i+1)}))];
const millimetresToThousandths=value=>Number(value).toFixed(3).replace('.',',');
const junctionChoices=[inheritedMotion,...Array.from({length:10},(_,i)=>({
  value:(i+1)/1000,label:millimetresToThousandths((i+1)/1000)}))];
export const formatDepthLevels=levels=>levels.map(level=>Number(level).toLocaleString('pl-PL',{
  minimumFractionDigits:2,maximumFractionDigits:5})).join(' → ');
const passNumber=value=>Number(value).toLocaleString('pl-PL',{maximumFractionDigits:6});
export const formatPassCorners=({feed,corner_feed,corner_distance_mm})=>
  corner_feed!==''&&corner_feed!=null&&Number(corner_feed)<Number(feed)
    ?`Zakręty i łuki ${passNumber(corner_feed)} mm/min · dojazd ${passNumber(corner_distance_mm??defaultCornerDistance)} mm`
    :'';
export const formatPassTravel=t=>t&&[
  'Wysokość '+passNumber(t.travel_clearance_mm)+' mm',
  'XY '+t.xy_feed_mm_min+' mm/min',
  'szybki Z '+t.isolation_rapid_z+' mm/min',
  'zjazd '+passNumber(t.plunge)+' mm/min '+(t.isolation_approach_mm
    ? 'od '+passNumber(t.isolation_approach_mm)+' mm nad mapą Z' : 'od góry'),
].join(' · ');
export const formatPassSettings=({depth,feed,power,stop_before,travel,...corners})=>[
  `${formatDepthLevels([depth])} mm`,`${feed} mm/min`,`${power/10}%`,
  formatPassCorners({feed,...corners}),
  formatPassTravel(travel),
  stop_before&&'zatrzymanie przed startem',
].filter(Boolean).join(' · ');

export function profileCutPasses(profile) {
  const count=profile.depth_passes??1, depth=profile.depth??profile.observations?.[0]?.depth??.05;
  const rows=profile.cut_passes??Array.from({length:count},(_,i)=>({
    depth:Number((depth*(i+1)/count).toFixed(5)),feed:profile.conditions.feed,power:profile.conditions.power}));
  return rows.map(row=>{
    const limit='corner_feed' in row?row.corner_feed:profile.corner_feed;
    return {...row,corner_feed:limit==null?'':Math.min(limit,row.feed),
      corner_distance_mm:row.corner_distance_mm??profile.corner_distance_mm??defaultCornerDistance};
  });
}

function legacyOutlinePasses(profile) {
  return profile.outline_passes??(profile.outline_feed==null?[]:[{
    depth:profile.outline_depth??profileCutPasses(profile).at(-1).depth,
    feed:profile.outline_feed,power:profile.outline_power??profile.conditions.power}]);
}

const motionKeys=['acceleration','junction_deviation'];
function initialMotion(profile) {
  const rows=[...profileCutPasses(profile),...legacyOutlinePasses(profile)];
  return Object.fromEntries(motionKeys.map(key=>{
    if(profile.motion)return [key,profile.motion[key]??''];
    const values=[...new Set(rows.map(row=>row[key]??''))];
    return [key,values.length===1?values[0]:null];
  }));
}

const numericPasses=rows=>rows.map(({depth,feed,power,stop_before,corner_feed,corner_distance_mm,travel})=>({
  ...(travel ? {travel} : {}),
  depth:Number(depth),feed:Number(feed),power:Number(power),...(stop_before?{stop_before:true}:{}),
  ...(corner_feed!==undefined?{corner_feed:corner_feed===''?null:Number(corner_feed),
    corner_distance_mm:Number(corner_distance_mm)}:{})}));
const validCorners=row=>(row.corner_feed===''||(row.corner_feed>=1&&Number(row.corner_feed)<=Number(row.feed)))&&
  row.corner_distance_mm>=.05&&row.corner_distance_mm<=5;
const validPasses=rows=>rows.every((row,index)=>row.depth>=.001&&row.depth<=.3&&
  row.feed>=1&&row.feed<=300&&row.power>=1&&row.power<=1000&&(!index||row.depth>=rows[index-1].depth))&&
  (!rows.length||rows.at(-1).depth>=.01);

const cornerSpeedFormat=new Intl.NumberFormat('pl-PL',{maximumFractionDigits:1});

function ProfileMotionEstimate({passes,motion,info}) {
  const estimates=profileBraking(passes,motion,info);
  const first=estimates.find(Boolean);
  if(!first)return null;
  const {referenceAxes,referenceAcceleration,referenceJunction}=first;
  const reference=[
    referenceAcceleration&&`${referenceAxes.join('/')} ${referenceAcceleration} mm/s²`,
    referenceJunction!=null&&`narożniki ${millimetresToThousandths(referenceJunction)} mm`,
  ].filter(Boolean);
  return <Disclosure className="profile-pass-motion" title="Szacunek hamowania">
    <p class="service-hint">Zakręt 90° z osi X na Y przy pełnym posuwie na prostej.</p>
    {estimates.map((estimate,index)=>{
      if(!estimate)return <p key={index} class="field-error">Uzupełnij posuw w przejeździe {index+1}.</p>;
      const {speed,brakingDistance}=estimate;
      return <output key={index} class="profile-motion-estimate">
        <span>Przejazd {index+1}<strong>{passNumber(passes[index].feed)} mm/min</strong></span>
        <span>Prędkość w rogu<strong>{cornerSpeedFormat.format(speed)} mm/min</strong></span>
        <span>Początek hamowania<strong>{brakingDistance>0?
          `${brakingDistance<.001?'< 0,001':millimetresToThousandths(brakingDistance)} mm przed rogiem`:'Bez zwalniania'}</strong></span>
      </output>;
    })}
    {reference.length>0&&<p class="service-hint">Wartości przyjęte bez odczytu sterownika · {reference.join(' · ')}</p>}
  </Disclosure>;
}

function PassList({id, rows, disabled, onChange, plunge, spinUp, station}) {
  const nav=useContext(ProfileNavigation);
  const depth=rows.at(-1).depth;
  const nextKey=useRef(rows.length);
  const [keys,setKeys]=useState(()=>rows.map((_,index)=>index));
  const [open,setOpen]=useState(0);
  const activeIndex=nav?.screen.index;
  function edit(index,key,value) {
    onChange(rows.map((row,i)=>i===index?{...row,[key]:value}:row));
  }
  function add(){
    const previous=rows.at(-1);
    const key=nextKey.current++;
    setKeys([...keys,key]);
    setOpen(key);
    onChange([...rows,{...previous,stop_before:false}]);
    nav?.open('passes-pass',`Przejazd ${rows.length+1}`,{index:rows.length});
  }
  function remove(index){
    const remaining=keys.filter((_,i)=>i!==index);
    if(open===keys[index])setOpen(remaining[Math.min(index,remaining.length-1)]??null);
    setKeys(remaining);
    onChange(rows.filter((_,i)=>i!==index));
    nav?.back();
  }
  return <div class="profile-pass-list">
    {(!nav||nav.screen.id==='vbit-edit')&&<div class="profile-pass-overview">
      {nav?<h3>Przejazdy ścieżek</h3>:<small>Głębokość od powierzchni PCB · do <strong>{Number(depth)>0?formatDepthLevels([depth]):'—'} mm</strong></small>}
      <button type="button" class="profile-pass-add text-button" disabled={disabled||rows.length===4} onClick={add}>
        <IconPlus size={16} aria-hidden="true"/> Dodaj przejazd
      </button>
    </div>}
    {nav&&nav.screen.id==='vbit-edit'&&<div class="profile-row-group">
      {rows.map((row,index)=><ProfilePageRow key={keys[index]} label={`Przejazd ${index+1}`}
        summary={formatDepthLevels([row.depth])+' mm · '+row.feed+' mm/min · '+probeNumber(row.power/10)+'%'+(row.stop_before?' · postój':'')+(!row.travel?' · stanowisko':'')}
        onClick={()=>nav.open('passes-pass',`Przejazd ${index+1}`,{index})}/>)}
    </div>}
    {rows.map((row,index)=>{
      if(nav&&(nav.screen.id==='vbit-edit'||activeIndex!==index))return null;
      const key=keys[index], expanded=open===key, invalid=!validCorners(row);
      const panel=`${id}-${key}-panel`, title=`${id}-${key}-title`;
      const corners=formatPassCorners(row);
      const passFields=<PassFields id={id+'-'+key} row={row} invalid={invalid} disabled={disabled}
        plunge={plunge} spinUp={spinUp} station={station} edit={(name,value)=>edit(index,name,value)}/>;
      if(nav)return <div class="profile-pass-page" key={key}>
          {passFields}
          {rows.length>1&&<button type="button" class="profile-delete" disabled={disabled}
            onClick={()=>remove(index)}><IconTrash size={17} aria-hidden="true"/>Usuń przejazd</button>}
      </div>;
      return <div class={`profile-pass-card${expanded?' is-open':''}`} key={key}>
      <div class="profile-pass-header">
        <button id={title} type="button" class="profile-pass-toggle" aria-expanded={expanded} aria-controls={panel}
          onClick={()=>setOpen(expanded?null:key)}>
          <IconChevronDown size={16} aria-hidden="true"/>
          <span class="profile-pass-title">Przejazd {index+1}</span>
          <span class="profile-pass-values">
            <span>{formatDepthLevels([row.depth])} mm · {passNumber(row.feed)} mm/min · {passNumber(row.power/10)}%</span>
            {corners&&<span>{corners}</span>}
            {row.stop_before&&<span>Postój przed startem</span>}
            {invalid&&<span class="profile-pass-invalid">Sprawdź zakręty</span>}
          </span>
        </button>
        {rows.length>1&&<button type="button" class="profile-pass-remove" aria-label={`Usuń przejazd ${index+1}`}
          disabled={disabled} onClick={()=>remove(index)}><IconTrash size={16} aria-hidden="true"/></button>}
      </div>
      <div class="profile-pass-body" id={panel} role="group" aria-labelledby={title} hidden={!expanded}>
      {passFields}
      </div>
    </div>;})}
  </div>;
}

export function ParkedPass({controller,job}) {
  const pass=job?.parked_pass, cnc=controller.cnc.value;
  if(!pass)return null;
  return <div class="stage-actions" role="group" aria-label="Frezarka oczekuje na przejazd">
    <span>Oczekuje w zerze X/Y · 2 mm nad materiałem</span>
    <button type="button" class="primary" disabled={!controller.known.value||!cnc.fresh||
      cnc.state!=='Idle'||cnc.probe_triggered!==false||!!controller.pending.value}
      onClick={()=>controller.send({action:'job_pass_start',job_id:job.id,pass_kind:pass.kind,
        pass_number:pass.number,confirmed:true})}>
      Uruchom przejazd {pass.number}{pass.kind==='outline'?' obrysu':''}
    </button>
  </div>;
}

function GrooveWidthTable({tool,custom,onCustom}) {
  const tip=Number(tool.tip),angle=Number(tool.angle);
  const depth=grooveDepth(custom);
  const validTool=Number.isFinite(nominalGrooveWidth(tip,angle,.1));
  const invalid=!!custom.trim()&&!Number.isFinite(depth);
  function result(value){
    const width=nominalGrooveWidth(tip,angle,value);
    return Number.isFinite(width)?millimetresToThousandths(width)+' mm':'—';
  }
  const error=!validTool?'Sprawdź szerokość końcówki i kąt frezu.':
    invalid?'Wpisz głębokość większą od zera.':'';
  return <div class="groove-calculator">
    <table aria-label="Szerokość rowka z geometrii frezu">
      <thead><tr><th scope="col">Głębokość</th><th scope="col">Szerokość rowka</th></tr></thead>
      <tbody>
        {[.1,.2].map(value=><tr key={value}>
          <th scope="row">{grooveMm(value)} mm</th><td>{result(value)}</td>
        </tr>)}
        <tr>
          <th scope="row">
            <label class="groove-input">
              <input id="groove-depth" type="text" inputMode="decimal" autoComplete="off"
                placeholder="Własna" aria-label="Własna głębokość w mm" aria-describedby="groove-note"
                aria-invalid={invalid} value={custom} onInput={e=>onCustom(e.currentTarget.value)}
                onKeyDown={e=>{if(e.key==='Enter'){e.preventDefault();e.currentTarget.blur();}}}/>
              <span>mm</span>
            </label>
          </th>
          <td><output for="groove-depth" aria-label="Szerokość rowka dla własnej głębokości">{result(depth)}</output></td>
        </tr>
      </tbody>
    </table>
    <p id="groove-note" class={error?'field-error':'service-hint'} aria-live="polite">
      {error||'Jeden tor frezu, bez korekty z kalibracji.'}
      {!error&&(depth<.01||depth>.3)&&' Ta głębokość wykracza poza zakres przejazdu 0,01–0,30 mm.'}
    </p>
  </div>;
}

export function ProfileSettings({controller,profile,creating,locked,deleteButton,onSaved,onCancel,onDirty,
  testSummary,calibrationSummary,cycleActive}) {
  const nav=useContext(ProfileNavigation);
  const base=creating?defaultProfile:profile;
  const readonly=!creating&&profile.id==='default';
  const info=controller.cnc.value.info;
  const [name,setName]=useState(creating?'':profile.name);
  const [tool,setTool]=useState({...base.conditions});
  const [calculatorDepth,setCalculatorDepth]=useState('');
  const [overlap,setOverlap]=useState(creating?0:base.isolation_overlap_percent);
  const [passes,setPasses]=useState(()=>creating?[firstPass()]:profileCutPasses(base));
  const [motion,setMotion]=useState(()=>initialMotion(base));
  const [dirty,setDirty]=useState(false),[error,setError]=useState(''),[saving,setSaving]=useState(false);
  const cutRows=numericPasses(passes);
  const final=cutRows.at(-1);
  const fromStation=passes.some(row=>!row.travel);
  const spinUp=passes.find(row=>row.travel)?.travel.spin_up;
  const common=fields.filter(([key])=>key!=='plunge'||fromStation);
  const schedulesValid=validPasses(cutRows);
  const motionValid=motionKeys.every(key=>motion[key]!==null);
  const motionSummary=[motion.acceleration&&`${motion.acceleration} mm/s²`,
    motion.junction_deviation&&`${millimetresToThousandths(motion.junction_deviation)} mm`].filter(Boolean).join(' · ');
  const valid=name.trim()&&passes.every(validCorners)&&schedulesValid&&motionValid&&common.every(([key,,,min,max])=>tool[key]!==''&&Number(tool[key])>=min&&Number(tool[key])<=max);
  const disabled=locked||saving;
  const unchangedCut=JSON.stringify(cutRows)===JSON.stringify(numericPasses(profileCutPasses(base)));
  const motionChanged=JSON.stringify(motion)!==JSON.stringify(initialMotion(base));
  const toolChanged=!unchangedCut||motionChanged||common.some(([key])=>Number(tool[key])!==Number(base.conditions[key]));
  function change(){setDirty(true);onDirty(true);setError('');}
  async function save(event) {
    event.preventDefault();
    if(readonly){onSaved();return;}
    if(!valid||disabled)return;
    setError('');setSaving(true);
    try {
      const payload={action:creating?'profile_create':'profile_update',source:'settings',name:name.trim(),
        profile_id:profile.id,profile_fingerprint:profile.fingerprint,
        ...(overlap!=null?{isolation_overlap_percent:overlap}:{}),
        ...((motionChanged||creating||(!base.motion&&motionKeys.some(key=>motion[key]!=='')))?
          {motion:Object.fromEntries(motionKeys.filter(key=>motion[key]!=='').map(key=>[key,motion[key]]))}:{}),
        ...(!unchangedCut||creating?{cut_passes:cutRows,corner_feed:null,corner_distance_mm:null}:{}),
        depth:final.depth,feed:final.feed,power:final.power,
        ...(!fromStation?{plunge:unchangedCut?Number(tool.plunge):final.travel.plunge}:{}),
        ...Object.fromEntries(common.map(([key])=>[key,Number(tool[key])]))};
      if(!await controller.send(payload)){
        setError(controller.profileError.value||'Nie zapisano ustawień.');return;
      }
      if(creating){
        const id=controller.createdProfile.value?.id;
        if(!id||!await controller.send({action:'profile_select',profile_id:id})){
          setError('Zapisano szkic. Wybierz go z listy profili.');onCancel();return;
        }
      }
      onSaved();
    }finally{setSaving(false);}
  }
  const renderField=([key,label,options,min,max,step,help])=><ParameterField key={key}
    id={`profile-${key}`} label={label} value={tool[key]??''} options={options} min={min} max={max} step={step} help={help}
    disabled={readonly||disabled} onChange={value=>{setTool({...tool,[key]:value});change();}}/>;
  const profileName=<ProfileNameField id="profile-name" value={name} maxLength={40} disabled={readonly||disabled}
    placeholder="Np. V30-015" onInput={e=>{setName(e.currentTarget.value);change();}} deleteButton={deleteButton}/>;
  const width=!creating&&base.model&&!toolChanged&&Number.isFinite(final?.depth)
    ?base.model.intercept_mm+base.model.slope*final.depth:null;
  const widthField=<div class="profile-isolation">
    <AppSelect id="profile-isolation" label="Szerokość izolacji" value={overlap}
      placeholder="Według zapisanego projektu" disabled={readonly||disabled}
      options={[{value:0,label:'1 tor'}, {value:50,label:'2 tory · zakładka 50%'},
        {value:75,label:'2 tory · zakładka 75%'}]}
      onChange={value=>{setOverlap(value);change();}}/>
    {width>0&&overlap!=null&&<small>Pas izolacji {overlap?'do ':''}
      {(width*(overlap?2-overlap/100:1)).toLocaleString('pl-PL',{maximumFractionDigits:3})} mm</small>}
    <small>{overlap==null?'Starszy profil zachowuje ustawienie każdej płytki. Wybierz szerokość, aby używać jej we wszystkich projektach.':
      'Tory obok siebie. Każdy korzysta z przejazdów w głąb z tego profilu.'}</small>
  </div>;
  const geometry=<div class="profile-tool-grid">{common.map(renderField)}
    {fromStation&&<p>Posuw zagłębiania dotyczy przejazdów korzystających z ustawień stanowiska.</p>}
    <GrooveWidthTable tool={tool} custom={calculatorDepth} onCustom={setCalculatorDepth}/>
  </div>;
  const motionFields=<>
    <div class="profile-pass-motion-fields">
      <AppSelect id="profile-acceleration" label="Przyspieszenie XYZ · mm/s²"
        value={motion.acceleration} options={accelerationChoices} disabled={readonly||disabled}
        onChange={value=>{setMotion({...motion,acceleration:value});change();}}/>
      <AppSelect id="profile-junction" label="Odchylenie na zakręcie · mm"
        value={motion.junction_deviation} options={junctionChoices} disabled={readonly||disabled}
        onChange={value=>{setMotion({...motion,junction_deviation:value});change();}}/>
      {spinUp!=null&&<AppSelect id="profile-spin-up" label="Rozruch wrzeciona" value={spinUp}
        options={[...new Set([...delays,spinUp])].sort((a,b)=>a-b).map(value=>({value,label:probeNumber(value)+' s'}))}
        disabled={readonly||disabled} onChange={value=>{setPasses(changeSpinUp(passes,value));change();}}/>}
    </div>
    <p class="service-hint">Dynamika jest wspólna dla profilu.{spinUp!=null&&' Rozruch liczymy raz przed pierwszym przejazdem.'}</p>
    <ProfileMotionEstimate passes={passes} motion={motion} info={info}/>
  </>;
  const cut=<PassList id="profile-cut" rows={passes} disabled={readonly||disabled}
    station={probeSettings(controller.cnc.value)} plunge={tool.plunge} spinUp={spinUp}
    onChange={rows=>{setPasses(rows);change();}}/>;
  const guidance=<>
    {readonly&&<p class="service-hint">Profil domyślny ma stałe parametry. Aby zapisać kalibrację, wybierz „Nowy profil”.</p>}
    {profile.model&&!creating&&toolChanged&&<p class="service-hint" role="status">Zapisana kalibracja pozostanie w profilu. Po zmianie warunków sprawdź szerokość rowka.</p>}
    {!schedulesValid&&<p class="field-error" role="status">Głębokości nie mogą maleć. Głębokość całkowita: 0,01–0,30 mm.</p>}
    {!motionValid&&<p class="field-error" role="status">Starszy profil ma różne nastawy przejazdów. Wybierz wspólne wartości w Dynamice ruchu.</p>}
    {error&&<p class="field-error" role="alert">{error}</p>}
  </>;
  const actions=(creating||dirty||!nav)&&<ProfileFormActions
    onCancel={creating||dirty?onCancel:undefined} cancelDisabled={nav?saving:disabled}
    disabled={disabled||(!readonly&&!valid)} saving={saving} readonly={readonly}/>;
  const canExport=!creating&&!readonly&&!!profile.model;
  if(nav){
    const page=nav.screen.id;
    const open=(id,title)=>()=>nav.open(id,title);
    if(['test','calibration'].includes(page))return null;
    const overview=<>
      {profileName}
      {cut}
      <h3>Ustawienia wspólne</h3>
      {widthField}
      <div class="profile-row-group">
        <ProfilePageRow label="Geometria frezu" summary={passNumber(tool.angle)+'° · końcówka '+grooveMm(tool.tip)+' mm'} icon={IconAngle}
          onClick={open('geometry','Geometria')}/>
        <ProfilePageRow label="Dynamika i rozruch"
          summary={motionValid?[motionSummary||inheritedMotion.label,spinUp!=null?'rozruch '+probeNumber(spinUp)+' s':''].filter(Boolean).join(' · '):'Sprawdź ustawienia'} icon={IconGauge}
          onClick={open('motion','Dynamika i rozruch')}/>

      </div>
      <h3>Sprawdzenie narzędzia</h3>
      <div class="profile-row-group">
        <ProfilePageRow label="Test frezu" summary={testSummary} icon={IconFocus2} disabled={(creating||dirty)&&!cycleActive}
          onClick={open('test','Test frezu')}/>
        <ProfilePageRow label="Kalibracja" summary={calibrationSummary} icon={IconScanPosition} disabled={creating||dirty}
          onClick={open('calibration','Kalibracja')}/>
      </div>
      {canExport&&<div class="profile-row-group">
        <ProfilePageRow label="Eksport do CAM" icon={IconDownload} disabled={disabled||dirty} onClick={()=>exportProfile(profile)}/>
      </div>}
    </>;
    return <form key={page} class="profile-setup mobile-vbit-settings" onSubmit={save}>
      {page==='vbit-edit'&&overview}
      {page==='geometry'&&geometry}
      {page==='motion'&&motionFields}
      {page==='passes-pass'&&cut}
      {(page!=='vbit-edit'||creating||dirty||error)&&guidance}
      {actions}
    </form>;
  }
  return <form class="profile-setup" onSubmit={save}>
    {profileName}
    <fieldset class="profile-fieldset"><legend>Przejazdy ścieżek</legend>{cut}</fieldset>
    {widthField}
    <fieldset class="profile-fieldset"><legend>Geometria frezu</legend>{geometry}</fieldset>
    <fieldset class="profile-fieldset"><legend>Dynamika i rozruch</legend>{motionFields}</fieldset>
    {guidance}
    {actions}
    {canExport&&<div class="profile-management"><button type="button" disabled={disabled||dirty}
      onClick={()=>exportProfile(profile)}>Eksport do CAM</button></div>}
  </form>;
}
