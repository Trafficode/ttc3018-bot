import {useContext,useRef,useState} from 'preact/hooks';
import {IconAngle,IconChevronDown,IconDownload,IconFocus2,IconGauge,IconPlus,IconScanPosition,IconStack2,IconTrash} from '@tabler/icons-preact';
import {ParameterField} from './ParameterField.jsx';
import {AppSelect} from './AppSelect.jsx';
import {estimateRightAngle} from './pass-motion.js';
import {fineFeedPresets} from './pcb-fields.js';
import {ProfileNavigation,ProfilePageRow} from './ProfileNavigation.jsx';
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
  ['depth','Głębokość końcowa · mm',[.01,.02,.03,.04,.05,.06,.07,.08,.09,.1,.12,.15,.2,.25,.3],.01,.3,.001,'Odległość od zmierzonej powierzchni PCB do dna gotowego rowka.'],
  ['tip','Końcówka frezu · mm',[.05,.1,.15,.2,.3,.4,.5],.01,.5,.01,'Szerokość czubka frezu V z oznaczenia narzędzia.'],
  ['angle','Kąt frezu · °',[10,15,20,30,45,60,90],10,90,1,'Pełny kąt ostrza.'],
  ['plunge','Wejście Z · mm/min',[1,5,...fineFeedPresets,30,40,50,75,100],1,100,1,'Prędkość opuszczania frezu. Sondowanie ma osobny posuw.'],
  ['power','Prędkość obrotowa wrzeciona · %',[100,200,300,400,500,600,700,800,900,1000],1,1000,1,'Prędkość zadana na skali panelu: 100% odpowiada S1000. Panel nie mierzy rzeczywistych obrotów.'],
];
const feedChoices=[5,...fineFeedPresets,...Array.from({length:56},(_,i)=>25+i*5)];
const optionalFeedChoices=[1,...feedChoices];
const cornerDistances=[.1,.2,.3,.5,.75,1,1.5,2,3,5];
const defaultCornerDistance=.5;
const commonFields=['tip','angle','plunge'];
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
export const formatPassSettings=({depth,feed,power,stop_before,...corners})=>[
  `${formatDepthLevels([depth])} mm`,`${feed} mm/min`,`${power/10}%`,
  formatPassCorners({feed,...corners}),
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

function feedOptions(value) {
  const values=[...feedChoices];
  if(value!==''&&!values.includes(Number(value)))values.push(Number(value));
  return values.sort((a,b)=>a-b).map(feed=>({value:String(feed),label:String(feed)}));
}

const numericPasses=rows=>rows.map(({depth,feed,power,stop_before,corner_feed,corner_distance_mm})=>({
  depth:Number(depth),feed:Number(feed),power:Number(power),...(stop_before?{stop_before:true}:{}),
  ...(corner_feed!==undefined?{corner_feed:corner_feed===''?null:Number(corner_feed),
    corner_distance_mm:Number(corner_distance_mm)}:{})}));
const validCorners=row=>(row.corner_feed===''||(row.corner_feed>=1&&Number(row.corner_feed)<=Number(row.feed)))&&
  row.corner_distance_mm>=.05&&row.corner_distance_mm<=5;
const validPasses=rows=>rows.every((row,index)=>row.depth>=.001&&row.depth<=.3&&
  row.feed>=1&&row.feed<=300&&row.power>=1&&row.power<=1000&&(!index||row.depth>=rows[index-1].depth))&&
  (!rows.length||rows.at(-1).depth>=.01);

const cornerSpeedFormat=new Intl.NumberFormat('pl-PL',{maximumFractionDigits:1});

function PassMotionEstimate({row,info}) {
  const estimate=estimateRightAngle(row,info);
  if(!estimate)return null;
  const {speed,brakingDistance,referenceAxes,referenceAcceleration,referenceJunction}=estimate;
  const reference=[
    referenceAcceleration&&`${referenceAxes.join('/')} ${referenceAcceleration} mm/s²`,
    referenceJunction!=null&&`narożniki ${millimetresToThousandths(referenceJunction)} mm`,
  ].filter(Boolean);
  return <output class="profile-motion-estimate">
    <small>Szacunek dla zakrętu 90° X → Y przy pełnym posuwie na prostej.</small>
    <span class="profile-motion-results">
      <span>Prędkość w rogu <strong>{cornerSpeedFormat.format(speed)} mm/min</strong></span>
      <span>Początek hamowania <strong>{brakingDistance>0?
        `${brakingDistance<.001?'< 0,001':millimetresToThousandths(brakingDistance)} mm przed rogiem`:'Pełny posuw przez róg'}</strong></span>
    </span>
    {reference.length>0&&<small>Do obliczeń bez odczytu sterownika: {reference.join(' · ')}.</small>}
  </output>;
}

function PassList({id, rows, disabled, onChange, info, motion}) {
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
    {(!nav||nav.screen.id==='passes')&&<div class="profile-pass-overview">
      <small>Głębokość od powierzchni PCB · do <strong>{Number(depth)>0?formatDepthLevels([depth]):'—'} mm</strong></small>
      <button type="button" class="profile-pass-add text-button" disabled={disabled||rows.length===4} onClick={add}>
        <IconPlus size={16} aria-hidden="true"/> Dodaj przejazd
      </button>
    </div>}
    {nav&&nav.screen.id==='passes'&&<div class="profile-row-group">
      {rows.map((row,index)=><ProfilePageRow key={keys[index]} label={`Przejazd ${index+1}`}
        summary={formatPassSettings(row)}
        onClick={()=>nav.open('passes-pass',`Przejazd ${index+1}`,{index})}/>)}
    </div>}
    {rows.map((row,index)=>{
      if(nav&&(nav.screen.id==='passes'||activeIndex!==index))return null;
      const key=keys[index], expanded=open===key, invalid=!validCorners(row);
      const panel=`${id}-${key}-panel`, title=`${id}-${key}-title`;
      const corners=formatPassCorners(row);
      const passFields=<>
        <div class="profile-pass-fields">
          <ParameterField id={`${id}-${key}-depth`} label="Głębokość · mm" value={row.depth}
            options={fields[0][2]} min={.001} max={.3} step="any" disabled={disabled} onChange={value=>edit(index,'depth',value)}/>
          <AppSelect id={`${id}-${key}-feed`} label="Posuw XY · mm/min" value={String(row.feed)}
            options={feedOptions(row.feed)} disabled={disabled} onChange={value=>edit(index,'feed',value)}/>
          <ParameterField id={`${id}-${key}-power`} label="Wrzeciono · %" value={row.power}
            options={fields.find(([key])=>key==='power')[2]} min={1} max={1000} step={1} scale={.1}
            format={value=>`${value/10}%`} disabled={disabled} onChange={value=>edit(index,'power',value)}/>
            <ParameterField id={`${id}-${key}-corner-feed`} label="Zakręty i łuki · mm/min" value={row.corner_feed}
              options={optionalFeedChoices.filter(value=>value<=row.feed)} min={1} max={Number(row.feed)} step="any"
              emptyLabel="Jak posuw XY" help="Obowiązuje na dojeździe do narożnika i przez cały łuk."
              disabled={disabled} onChange={value=>edit(index,'corner_feed',value)}/>
            <ParameterField id={`${id}-${key}-corner-distance`} label="Dojazd · mm" value={row.corner_distance_mm}
              options={cornerDistances} min={.05} max={5} step="any"
              help="Odległość od początku wolniejszego odcinka do narożnika lub początku łuku."
              disabled={disabled} onChange={value=>edit(index,'corner_distance_mm',value)}/>
        </div>
        {invalid&&<small class="field-error" role="status">Posuw na zakrętach od 1 mm/min do posuwu XY, dojazd od 0,05 do 5 mm.</small>}
        <label class="profile-pass-wait"><input id={`${id}-${key}-stop`} type="checkbox"
          checked={!!row.stop_before} disabled={disabled}
          onChange={event=>edit(index,'stop_before',event.currentTarget.checked)}/>Zatrzymaj przed przejazdem</label>
      </>;
      const estimate=<details class="profile-pass-motion"><summary>Szacunek hamowania</summary>
        <PassMotionEstimate row={{feed:row.feed,...motion}} info={info}/>
      </details>;
      if(nav)return <div class="profile-pass-page" key={key}>
          {passFields}
          {estimate}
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
      {estimate}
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

export function ProfileSettings({controller,profile,creating,locked,deleteButton,onSaved,onCancel,onDirty,
  testSummary,calibrationSummary,cycleActive}) {
  const nav=useContext(ProfileNavigation);
  const base=creating?defaultProfile:profile;
  const readonly=!creating&&profile.id==='default';
  const info=controller.cnc.value.info;
  const [name,setName]=useState(creating?'':profile.name);
  const [tool,setTool]=useState({...base.conditions});
  const [passes,setPasses]=useState(()=>profileCutPasses(base));
  const [motion,setMotion]=useState(()=>initialMotion(base));
  const [dirty,setDirty]=useState(false),[error,setError]=useState(''),[saving,setSaving]=useState(false);
  const cutRows=numericPasses(passes);
  const final=cutRows.at(-1);
  const common=fields.filter(([key])=>commonFields.includes(key));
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
        ...((motionChanged||creating||(!base.motion&&motionKeys.some(key=>motion[key]!=='')))?
          {motion:Object.fromEntries(motionKeys.filter(key=>motion[key]!=='').map(key=>[key,motion[key]]))}:{}),
        ...(!unchangedCut||creating?{cut_passes:cutRows,corner_feed:null,corner_distance_mm:null}:{}),
        depth:final.depth,feed:final.feed,power:final.power,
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
  const profileName=
    <label class="parameter-field profile-name-field">Nazwa profilu<input id="profile-name" autoComplete="off" value={name} maxLength="40" disabled={readonly||disabled}
      placeholder="Np. V30-015" onInput={e=>{setName(e.currentTarget.value);change();}}/></label>;
  const geometry=<div class="profile-tool-grid">{common.map(renderField)}</div>;
  const motionFields=<>
    <div class="profile-pass-motion-fields">
      <AppSelect id="profile-acceleration" label="Przyspieszanie i hamowanie X/Y/Z · mm/s²"
        value={motion.acceleration} options={accelerationChoices} disabled={readonly||disabled}
        onChange={value=>{setMotion({...motion,acceleration:value});change();}}/>
      <AppSelect id="profile-junction" label="Przejazd przez narożniki · mm"
        value={motion.junction_deviation} options={junctionChoices} disabled={readonly||disabled}
        onChange={value=>{setMotion({...motion,junction_deviation:value});change();}}/>
    </div>
    <p class="service-hint">Wspólne dla wszystkich przejazdów tego profilu.</p>
  </>;
  const estimateMotion=Object.fromEntries(motionKeys.filter(key=>motion[key]).map(key=>[key,motion[key]]));
  const cut=<PassList id="profile-cut" rows={passes} disabled={readonly||disabled} info={info} motion={estimateMotion}
    onChange={rows=>{setPasses(rows);change();}}/>;
  const guidance=<>
    {readonly&&<p class="service-hint">Profil domyślny ma stałe parametry. Aby zapisać kalibrację, wybierz „Nowy profil”.</p>}
    {profile.model&&!creating&&toolChanged&&<p class="service-hint" role="status">Zapisana kalibracja pozostanie w profilu. Po zmianie warunków sprawdź szerokość rowka.</p>}
    {!schedulesValid&&<p class="field-error" role="status">Głębokości nie mogą maleć. Głębokość całkowita: 0,01–0,30 mm.</p>}
    {!motionValid&&<p class="field-error" role="status">Starszy profil ma różne nastawy przejazdów. Wybierz wspólne wartości w Dynamice ruchu.</p>}
    {error&&<p class="field-error" role="alert">{error}</p>}
  </>;
  const actions=(creating||dirty||!nav)&&<div class="button-row profile-actions">
    <button class="primary" type="submit" disabled={disabled||(!readonly&&!valid)}>
      {readonly?'Przejdź do testu':saving?'Zapisywanie…':nav?'Zapisz profil':'Zapisz i przejdź do testu'}</button>
    {(creating||dirty)&&<button type="button" disabled={nav?saving:disabled} onClick={onCancel}>{nav?'Anuluj zmiany':'Anuluj'}</button>}
  </div>;
  const canExport=!creating&&!readonly&&!!profile.model;
  if(nav){
    const page=nav.screen.id;
    const open=(id,title)=>()=>nav.open(id,title);
    if(['test','calibration'].includes(page))return null;
    const overview=<>
      <header class="profile-overview-heading">
        <div><h2>{name.trim()||(creating?'Nowy profil':profile.name)}</h2>
          <p>{passNumber(tool.angle)}° · końcówka {grooveMm(tool.tip)} mm</p>
        </div>
        {deleteButton}
      </header>
      <h3>Konfiguracja</h3>
      <div class="profile-row-group">
        <ProfilePageRow label="Geometria" summary={`Wejście Z ${passNumber(tool.plunge)} mm/min`} icon={IconAngle}
          onClick={open('geometry','Geometria')}/>
        <ProfilePageRow label="Dynamika ruchu"
          summary={motionValid?(motionSummary||inheritedMotion.label):'Sprawdź ustawienia'} icon={IconGauge}
          onClick={open('motion','Dynamika ruchu')}/>
        <ProfilePageRow label="Przejazdy ścieżek"
          summary={`${passes.length} ${passes.length===1?'przejazd':'przejazdy'} · do ${formatDepthLevels([final.depth])} mm`}
          icon={IconStack2} onClick={open('passes','Przejazdy ścieżek')}/>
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
      {page==='geometry'&&<>{profileName}{geometry}</>}
      {page==='motion'&&motionFields}
      {page.startsWith('passes')&&cut}
      {(page!=='vbit-edit'||creating||dirty||error)&&guidance}
      {actions}
    </form>;
  }
  return <form class="profile-setup" onSubmit={save}>
    {profileName}
    <fieldset class="profile-fieldset"><legend>Wspólne</legend>{geometry}</fieldset>
    <fieldset class="profile-fieldset"><legend>Dynamika ruchu</legend>{motionFields}</fieldset>
    <fieldset class="profile-fieldset"><legend>Frezowanie ścieżek</legend>{cut}</fieldset>
    {guidance}
    {actions}
    {canExport&&<div class="profile-management"><button type="button" disabled={disabled||dirty}
      onClick={()=>exportProfile(profile)}>Eksport do CAM</button></div>}
  </form>;
}
