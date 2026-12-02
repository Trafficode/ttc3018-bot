import {useState} from 'preact/hooks';
import {IconPlus,IconTrash} from '@tabler/icons-preact';
import {ParameterField} from './ParameterField.jsx';
import {AppSelect} from './AppSelect.jsx';
import {estimateRightAngle} from './pass-motion.js';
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
  ['plunge','Wejście Z · mm/min',[1,5,10,15,20,30,40,50,75,100],1,100,1,'Prędkość opuszczania frezu. Sondowanie ma osobny posuw.'],
  ['power','Prędkość obrotowa wrzeciona · %',[100,200,300,400,500,600,700,800,900,1000],1,1000,1,'Prędkość zadana na skali panelu: 100% odpowiada S1000. Panel nie mierzy rzeczywistych obrotów.'],
];
const feedChoices=Array.from({length:60},(_,i)=>(i+1)*5);
const optionalFeedChoices=[1,...feedChoices];
const commonFields=['tip','angle','plunge'];
const inheritedMotion={value:'',label:'Z ustawień sterownika'};
const accelerationChoices=[inheritedMotion,...Array.from({length:10},(_,i)=>({value:i+1,label:String(i+1)}))];
const millimetresToThousandths=value=>Number(value).toFixed(3).replace('.',',');
const junctionChoices=[inheritedMotion,...Array.from({length:10},(_,i)=>({
  value:(i+1)/1000,label:millimetresToThousandths((i+1)/1000)}))];
export const formatDepthLevels=levels=>levels.map(level=>Number(level).toLocaleString('pl-PL',{
  minimumFractionDigits:2,maximumFractionDigits:5})).join(' → ');
export const formatPassSettings=({depth,feed,power,stop_before,acceleration,junction_deviation})=>[
  `${formatDepthLevels([depth])} mm`,`${feed} mm/min`,`${power/10}%`,
  acceleration&&`rozpędzanie i hamowanie ${acceleration} mm/s²`,
  junction_deviation&&`narożniki ${millimetresToThousandths(junction_deviation)} mm`,
  stop_before&&'zatrzymanie przed startem',
].filter(Boolean).join(' · ');

function initialPasses(profile) {
  const count=profile.depth_passes??1, depth=profile.depth??profile.observations?.[0]?.depth??.05;
  return profile.cut_passes??Array.from({length:count},(_,i)=>({
    depth:Number((depth*(i+1)/count).toFixed(5)),feed:profile.conditions.feed,power:profile.conditions.power}));
}

function initialOutline(profile) {
  return profile.outline_passes??(profile.outline_feed==null?[]:[{
    depth:profile.outline_depth??initialPasses(profile).at(-1).depth,
    feed:profile.outline_feed,power:profile.outline_power??profile.conditions.power}]);
}

function feedOptions(value) {
  const values=[...feedChoices];
  if(value!==''&&!values.includes(Number(value)))values.push(Number(value));
  return values.sort((a,b)=>a-b).map(feed=>({value:String(feed),label:String(feed)}));
}

const numericPasses=rows=>rows.map(({depth,feed,power,stop_before,acceleration,junction_deviation})=>({
  depth:Number(depth),feed:Number(feed),power:Number(power),...(stop_before?{stop_before:true}:{}),
  ...(acceleration?{acceleration}:{}),...(junction_deviation?{junction_deviation}:{})}));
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

function PassList({id, rows, fallback, optional=false, disabled, onChange, info}) {
  const depth=rows.at(-1)?.depth;
  function edit(index,key,value) {
    onChange(rows.map((row,i)=>i===index?{...row,[key]:value}:row));
  }
  function add(){
    const previous=rows.at(-1);
    onChange([...rows,{...(previous||fallback),stop_before:false}]);
  }
  return <div class="profile-pass-list">
    <strong>Całkowita głębokość: {rows.length?(Number(depth)>0?`${formatDepthLevels([depth])} mm`:'—'):'obrys wyłączony'}</strong>
    {rows.length>0&&<small>Każdą głębokość liczymy od powierzchni PCB. Przejazdy jadą tym samym torem XY.</small>}
    {rows.map((row,index)=><div class="profile-pass-row" key={index}>
      <strong>Przejazd {index+1}</strong>
      <ParameterField id={`${id}-${index}-depth`} label="Głębokość od powierzchni · mm" value={row.depth}
        options={fields[0][2]} min={.001} max={.3} step="any" disabled={disabled} onChange={value=>edit(index,'depth',value)}/>
      <AppSelect id={`${id}-${index}-feed`} label="Posuw XY · mm/min" value={String(row.feed)}
        options={feedOptions(row.feed)} disabled={disabled} onChange={value=>edit(index,'feed',value)}/>
      <ParameterField id={`${id}-${index}-power`} label="Zadane obroty wrzeciona · %" value={row.power}
        options={fields.find(([key])=>key==='power')[2]} min={1} max={1000} step={1} scale={.1}
        format={value=>`${value/10}%`} disabled={disabled} onChange={value=>edit(index,'power',value)}/>
      {(optional||rows.length>1)&&<button type="button" class="profile-pass-remove" aria-label={`Usuń przejazd ${index+1}`}
        disabled={disabled} onClick={()=>onChange(rows.filter((_,i)=>i!==index))}><IconTrash size={17} aria-hidden="true"/></button>}
      <fieldset class="profile-pass-motion"><legend>Dynamika ruchu</legend>
        <AppSelect id={`${id}-${index}-acceleration`} label="Przyspieszanie i hamowanie X/Y/Z · mm/s²"
          value={row.acceleration??''} options={accelerationChoices} disabled={disabled}
          onChange={value=>edit(index,'acceleration',value)}/>
        <AppSelect id={`${id}-${index}-junction`} label="Przejazd przez narożniki · mm"
          value={row.junction_deviation??''} options={junctionChoices} disabled={disabled}
          onChange={value=>edit(index,'junction_deviation',value)}/>
        <PassMotionEstimate row={row} info={info}/>
      </fieldset>
      <label class="profile-pass-wait"><input id={`${id}-${index}-stop`} type="checkbox"
        checked={!!row.stop_before} disabled={disabled}
        onChange={event=>edit(index,'stop_before',event.currentTarget.checked)}/>Zatrzymaj przed przejazdem</label>
    </div>)}
    <button type="button" class="profile-pass-add text-button" disabled={disabled||rows.length===4} onClick={add}>
      <IconPlus size={18} aria-hidden="true"/> Dodaj przejazd
    </button>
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

export function ProfileSettings({controller,profile,creating,locked,ask,onSaved,onCancel,onDirty}) {
  const base=creating?defaultProfile:profile;
  const readonly=!creating&&profile.id==='default';
  const info=controller.cnc.value.info;
  const [name,setName]=useState(creating?'':profile.name);
  const [tool,setTool]=useState({...base.conditions});
  const [passes,setPasses]=useState(()=>initialPasses(base));
  const [outline,setOutline]=useState(()=>initialOutline(base));
  const [cornerFeed,setCornerFeed]=useState(base.corner_feed??'');
  const [dirty,setDirty]=useState(false),[error,setError]=useState(''),[saving,setSaving]=useState(false);
  const cutRows=numericPasses(passes), edgeRows=numericPasses(outline);
  const final=cutRows.at(-1);
  const cornerValid=cornerFeed===''||(Number(cornerFeed)>=1&&Number(cornerFeed)<=final.feed);
  const common=fields.filter(([key])=>commonFields.includes(key));
  const schedulesValid=validPasses(cutRows)&&validPasses(edgeRows);
  const valid=name.trim()&&cornerValid&&schedulesValid&&common.every(([key,,,min,max])=>tool[key]!==''&&Number(tool[key])>=min&&Number(tool[key])<=max);
  const disabled=locked||saving;
  const unchangedCut=JSON.stringify(cutRows)===JSON.stringify(numericPasses(initialPasses(base)));
  const unchangedOutline=JSON.stringify(edgeRows)===JSON.stringify(numericPasses(initialOutline(base)));
  const toolChanged=!unchangedCut||common.some(([key])=>Number(tool[key])!==Number(base.conditions[key]));
  function change(){setDirty(true);onDirty(true);setError('');}
  async function save(event) {
    event.preventDefault();
    if(readonly){onSaved();return;}
    if(!valid||disabled)return;
    setError('');setSaving(true);
    try {
      const payload={action:creating?'profile_create':'profile_update',source:'settings',name:name.trim(),
        profile_id:profile.id,profile_fingerprint:profile.fingerprint,
        ...(!unchangedCut||creating?{cut_passes:cutRows}:{}),
        ...(!unchangedOutline||creating?{outline_passes:edgeRows}:{}),
        corner_feed:cornerFeed===''?null:Number(cornerFeed),
        ...final,...Object.fromEntries(common.map(([key])=>[key,Number(tool[key])]))};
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
  return <form class="profile-setup" onSubmit={save}>
    <label class="parameter-field profile-name-field">Nazwa profilu<input id="profile-name" autoComplete="off" value={name} maxLength="40" disabled={readonly||disabled}
      placeholder="Np. V30-015" onInput={e=>{setName(e.currentTarget.value);change();}}/></label>
    <fieldset class="profile-fieldset"><legend>Wspólne</legend><div class="profile-tool-grid">
      {common.map(renderField)}
    </div></fieldset>
    <fieldset class="profile-fieldset"><legend>Frezowanie ścieżek</legend>
      <PassList id="profile-cut" rows={passes} disabled={readonly||disabled} info={info}
        onChange={rows=>{setPasses(rows);change();}}/>
      <div class="profile-tool-grid">
        <ParameterField id="profile-corner-feed" label="Posuw na zakrętach · mm/min" value={cornerFeed}
          options={optionalFeedChoices.filter(value=>value<=final.feed)} min={1} max={final.feed} step="any"
          emptyLabel="Jak posuw XY" help="Tylko test profilu. Zwolnienie 0,5 mm przed i za zakrętem."
          disabled={readonly||disabled} onChange={value=>{setCornerFeed(value);change();}}/>
    </div></fieldset>
    <fieldset class="profile-fieldset"><legend>Płytki obrys frezem V</legend>
      <PassList id="profile-outline" rows={outline} fallback={final} optional disabled={readonly||disabled} info={info}
        onChange={rows=>{setOutline(rows);change();}}/>
      {!outline.length&&<small>Obrys projektu jest wyłączony. Parametry opcjonalnego obrysu wzoru znajdziesz w etapie Test.</small>}
    </fieldset>
    {readonly&&<p class="service-hint">Profil domyślny ma stałe parametry. Aby zapisać kalibrację, wybierz „Nowy profil”.</p>}
    {profile.model&&!creating&&toolChanged&&<p class="service-hint" role="status">Zapisana kalibracja pozostanie w profilu. Po zmianie warunków sprawdź szerokość rowka.</p>}
    {!cornerValid&&<p class="field-error" role="status">Posuw na zakrętach musi mieścić się od 1 mm/min do posuwu XY.</p>}
    {!schedulesValid&&<p class="field-error" role="status">Głębokości nie mogą maleć. Głębokość całkowita: 0,01–0,30 mm.</p>}
    {error&&<p class="field-error" role="alert">{error}</p>}
    <div class="button-row profile-actions"><button class="primary" type="submit" disabled={disabled||(!readonly&&!valid)}>
      {readonly?'Przejdź do testu':saving?'Zapisywanie…':'Zapisz i przejdź do testu'}</button>
      {(creating||dirty)&&<button type="button" disabled={disabled} onClick={onCancel}>Anuluj</button>}</div>
    {!creating&&!readonly&&<div class="profile-management">
      {profile.model&&<button type="button" disabled={disabled||dirty} onClick={()=>exportProfile(profile)}>Eksport do CAM</button>}
      <button id="profile-delete" class="profile-delete" type="button" disabled={disabled||dirty}
        onClick={()=>ask('profile_delete',{profile_id:profile.id,profile_fingerprint:profile.fingerprint,name:profile.name})}><IconTrash size={17} aria-hidden="true"/>Usuń profil</button>
    </div>}
  </form>;
}
