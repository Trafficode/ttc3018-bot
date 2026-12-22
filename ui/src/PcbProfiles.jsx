import {useContext, useEffect, useState} from 'preact/hooks';
import {IconPlus,IconPencil,IconCircuitGround,IconGridDots,IconCut} from '@tabler/icons-preact';
import {AppSelect} from './AppSelect.jsx';
import {RetentionSelect} from './RetentionSelect.jsx';
import {initialProcessValues, profileValuesValid, friendlyError, toolFieldKeys, outlineEditorValues, outlineDefault} from './pcb-fields.js';
import {flowApi} from './PcbFlow.jsx';
import {ProfilePanel} from './ProfilePanel.jsx';
import {PcbNumber} from './PcbField.jsx';
import {ProfileDeleteButton,ProfileNavigation,ProfilePageRow} from './ProfileNavigation.jsx';
import {FieldHelp} from './FieldHelp.jsx';
import './tool-editor.css';

export const operationChoices = [{value:'isolation',label:'Ścieżki · frez V'},
  {value:'drilling',label:'Wiercenie otworów'}, {value:'outline',label:'Wycinanie obrysu'}];
const names = {drilling:'Wiercenie',outline:'Obrys'};
const basic = {drilling:['drillDiameterMm','drillFeed','drillOverrunMm'],
  outline:['millDiameterMm','stepDownMm','millFeed','millPlunge']};
const captions={
  millFeed:'Posuw XY', millPlunge:'Posuw Z', stepDownMm:'Krok w osi Z',
  drillFeed:'Posuw Z', drillOverrunMm:'W głąb podkładu', millOverrunMm:'W głąb podkładu'
};

function ProcessEditor({controller, profile, kind, ask, onDone}) {
  const nav=useContext(ProfileNavigation);
  const legacy = profile && !profile.kind;
  const [name,setName] = useState(profile ? `${profile.name}${legacy ? ` · ${names[kind]}` : ''}` : '');
  const [values,setValues] = useState(() => kind==='outline' ? outlineEditorValues(profile?.values) : ({...initialProcessValues,drillDiameterMm:0,drillOverrunMm:'',...profile?.values}));
  const [confirmed,setConfirmed] = useState(false), [error,setError] = useState(''), [busy,setBusy] = useState(false);
  const locked = busy || !controller.known.value || controller.active.value || !!controller.pending.value;
  const complete = profileValuesValid(values,kind) && basic[kind].every(key=>values[key]!=='' && values[key]!==undefined);
  useEffect(()=>()=>nav?.setDirty(false),[nav?.setDirty]);
  function change(key,value) { setValues({...values,[key]:value}); setConfirmed(false); setError(''); nav?.setDirty(true); }
  const field = (key,label=captions[key]) => <PcbNumber key={key} name={key} label={label} value={values[key]} disabled={locked}
    prefix={`profile-${kind}`} onChange={value=>change(key,value)}/>;
  async function save(event) {
    event.preventDefault();
    if (locked || !confirmed || !complete) return;
    setBusy(true); setError('');
    const body = {name,kind,confirmedTools:true,
      values:Object.fromEntries(toolFieldKeys(kind,values).map(key=>[key,Number(values[key])]))};
    if (kind==='outline') Object.assign(body.values,{retention:values.retention,outlineDepthMode:'remaining'});
    if (profile && !legacy) Object.assign(body,{id:profile.id,expectedFingerprint:profile.fingerprint});
    try { await flowApi(controller,'/api/pcb-profiles/save',{method:'POST',body:JSON.stringify(body)}); onDone(); }
    catch(cause) { setError(friendlyError(cause.message)); }
    finally { setBusy(false); }
  }
  function remove(){
    ask('process_profile_delete',{name:profile.name,legacy,execute:async()=>{
      setError('');
      try {
        const result=await flowApi(controller,'/api/pcb-profiles/delete',{method:'POST',
          body:JSON.stringify({id:profile.id,fingerprint:profile.fingerprint,confirmed:true})});
        onDone(await result.json());
        controller.info('Profil usunięty.');
      } catch(cause) {
        setError(friendlyError(cause.message));
        throw cause;
      }
    }});
  }
  const drilling=kind==='drilling';
  return <form class="process-editor tool-editor" onSubmit={save}>
    <label class="tool-name">Nazwa profilu
      <input value={name} maxLength={60} required disabled={locked}
        placeholder={drilling?'Np. wiertła do PCB':'Np. frez płaski · FR4'}
        onInput={event=>{setName(event.currentTarget.value);nav?.setDirty(true);}}/>
    </label>
    {legacy&&<p class="pcb-help">Zapis utworzy osobny profil. Starszy zestaw pozostanie dostępny.</p>}
    <section aria-labelledby="process-tool-title">
      <div class="tool-section-title">
        <h3 id="process-tool-title">{drilling?'Wiercenie':'Frezowanie obrysu'}</h3>
        <FieldHelp id={`profile-${kind}-guide`} label={drilling?'Zasady wiercenia':'Zasady wycinania'}>
          Grubość laminatu podasz przy zleceniu. {drilling?
            'Uwzględnij stożek wiertła i zapas na nierówności. Zapewnij odpowiednio gruby podkład.':
            'Dobierz długość ostrzy frezu oraz grubość podkładu do wycinanej płytki.'}
        </FieldHelp>
        <small>Wrzeciono 100%</small>
      </div>
      <div class={`tool-fields ${kind}-fields`}>{basic[kind].map(key=>field(key))}</div>
      {drilling&&<p class="pcb-help">Głębokość wiercenia to grubość PCB plus wejście czubka w podkład.</p>}
      {drilling&&profile&&profile.values.drillOverrunMm===undefined&&<p class="pcb-help">Starszy profil doliczał stożek wiertła. Podaj teraz całe zagłębienie czubka w podkładzie i zapisz profil.</p>}
    </section>
    {!drilling&&<section aria-labelledby="process-release-title">
      <div class="tool-section-title"><h3 id="process-release-title">Oddzielenie płytki</h3></div>
      <div class="tool-fields release-fields">
        <RetentionSelect id="profile-outline-retention" label="Sposób cięcia" value={values.retention} disabled={locked}
          onChange={value=>change('retention',value)}/>
        {values.retention!=='through'&&field('remainingMm',values.retention==='tabs'?'Grubość mostka':'Grubość warstwy')}
        {values.retention!=='skin'&&field('millOverrunMm')}
      </div>
      {values.retention==='tabs'&&<p class="pcb-help">Automatyczna szerokość mostków · {outlineDefault('tabWidthMm',values).toLocaleString('pl-PL')} mm</p>}
      {values.retention==='through'&&<p class="pcb-help">Cięcie bez mostków wymaga osobnego potwierdzenia mocowania przy zleceniu.</p>}
    </section>}
    <div class="tool-review">
      <label class="cam-confirm"><input type="checkbox" checked={confirmed} disabled={locked}
        onChange={event=>setConfirmed(event.currentTarget.checked)}/>
        <span>Parametry odpowiadają mojemu narzędziu i mocowaniu.</span></label>
      {!complete&&<p class="pcb-help">{drilling?'Uzupełnij parametry wiercenia.':'Uzupełnij parametry obrysu.'}</p>}
      {error&&<p role="alert">{error}</p>}
      <div class="tool-actions">
        <button type="button" disabled={busy||!!controller.pending.value} onClick={()=>onDone()}>Anuluj</button>
        <button type="submit" class="primary" disabled={locked||!name.trim()||!confirmed||!complete}>
          {busy?'Zapisywanie…':'Zapisz profil'}
        </button>
      </div>
    </div>
    {profile&&<div class="tool-delete"><ProfileDeleteButton disabled={locked} onClick={remove}/></div>}
  </form>;
}

export function PcbProfiles({controller,kind,ask}) {
  const nav=useContext(ProfileNavigation);
  const [store,setStore]=useState(null), [editing,setEditing]=useState(null), [error,setError]=useState('');
  async function refresh() {
    try {setStore(await (await flowApi(controller,'/api/pcb-profiles')).json());setError('');}
    catch(cause) {setError(cause.message);}
  }
  useEffect(()=>{refresh();},[]);
  const profiles=(store?.profiles||[]).filter(profile=>!profile.kind || profile.kind===kind);
  const showEditor=nav?nav.screen.id==='process-edit':!!editing;
  const summary=profile=>!profile.kind ? 'Starszy zestaw · utwórz osobną kopię' : kind==='drilling'
    ? profile.values.drillDiameterMm ? `Wiertło Ø${profile.values.drillDiameterMm} mm` : 'Średnice według pliku PCB'
    : `Frez Ø${profile.values.millDiameterMm} mm · ${{skin:'cienka warstwa',tabs:'mostki',through:'na wylot'}[profile.values.retention]}`;
  function edit(profile){
    setEditing(profile);
    nav?.open('process-edit',profile.name||'Nowy profil');
  }
  function done(updated){
    setEditing(null);
    if(nav){nav.setDirty(false);nav.home();}
    if(updated){setStore(updated);setError('');}else refresh();
  }
  return <section class="process-profiles">
    {(!nav||!showEditor)&&<div class="process-heading">{!nav&&<h2>Profile · {names[kind]}</h2>}
      {!showEditor && <button type="button" disabled={controller.active.value} onClick={()=>edit({})}>
        <IconPlus size={17}/>Nowy profil</button>}</div>
    }
    {showEditor ? <ProcessEditor controller={controller} kind={kind} ask={ask} profile={editing?.id?editing:null} onDone={done}/> : <>
      {store&&!profiles.length && <p>Zapisz parametry narzędzia. Wybierzesz profil w projekcie PCB.</p>}
      <div class={nav?'profile-row-group':'process-list'}>{profiles.map(profile=>nav
        ?<ProfilePageRow key={profile.id} label={profile.name} summary={summary(profile)}
          disabled={controller.active.value} onClick={()=>edit(profile)}/>
        :<button type="button" key={profile.id} disabled={controller.active.value} onClick={()=>edit(profile)}>
          <span><strong>{profile.name}</strong><small>{summary(profile)}</small></span><IconPencil size={17}/>
        </button>)}</div>
    </>}
    {(error || store?.error) && <p role="alert">{error || store.error}</p>}
  </section>;
}

export const mobileProfiles={
  isolation:{label:'Frez V',value:'Ścieżki',icon:IconCircuitGround},
  drilling:{label:'Wiertła',value:'Otwory',icon:IconGridDots},
  outline:{label:'Frezy do obrysu',value:'Wycinanie',icon:IconCut},
};

export function ProfileHub({controller,cnc,ask,kind,onKindChange}) {
  const nav=useContext(ProfileNavigation);
  if(nav){
    if(nav.kind==='isolation')return <ProfilePanel controller={controller} cnc={cnc} ask={ask}/>;
    if(nav.kind)return <PcbProfiles key={nav.kind} controller={controller} kind={nav.kind} ask={ask}/>;
    return <section class="profile-hub profile-screen-content">
      <h2>Profile</h2>
      <div class="profile-row-group">
        {Object.entries(mobileProfiles).map(([id,{label,value,icon}])=><ProfilePageRow key={id}
          label={label} summary={value} icon={icon} onClick={()=>nav.open(id,label)}/>)}
      </div>
    </section>;
  }
  const operationSelector=<AppSelect id="profile-operation" label="Rodzaj obróbki" value={kind}
      options={operationChoices} onChange={onKindChange}/>;
  return <section class="profile-hub">
    {operationSelector}
    {kind==='isolation' ? <ProfilePanel controller={controller} cnc={cnc} ask={ask}/>
      : <PcbProfiles key={kind} controller={controller} kind={kind} ask={ask}/>}
  </section>;
}
