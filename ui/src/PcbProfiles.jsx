import {useContext, useEffect, useState} from 'preact/hooks';
import {IconPlus,IconPencil,IconCheck} from '@tabler/icons-preact';
import {mechanicalChoices, travelFields, mechanicalMotionDefaults, mechanicalPlunge, updateMechanical} from './mechanical-motion.js';
import {AppSelect} from './AppSelect.jsx';
import {RetentionSelect} from './RetentionSelect.jsx';
import {initialProcessValues, profileValuesValid, friendlyError, toolFieldKeys, outlineEditorValues, outlineDefault} from './pcb-fields.js';
import {flowApi} from './PcbFlow.jsx';
import {ProfilePanel} from './ProfilePanel.jsx';
import {PcbNumber} from './PcbField.jsx';
import {ProfileDeleteButton,ProfileFormActions,ProfileMotionTabs,ProfileNameField,ProfileNavigation,ProfilePageRow} from './ProfileNavigation.jsx';
import {FieldHelp} from './FieldHelp.jsx';
import './tool-editor.css';

import {probeNumber} from './probe-settings.js';
import {toolPresets} from './profile-motion.js';
import {toolStages} from './project-stages.js';
import './profile-hub.css';

export const operationChoices=toolStages.map(({id,label})=>({value:id,label}));
const names=Object.fromEntries(toolStages.map(stage=>[stage.id,stage.label]));
const basic = {drilling:['drillDiameterMm','drillFeed','drillOverrunMm'],
  outline:['millDiameterMm','stepDownMm','millFeed','millPlunge']};
const captions={
  millFeed:'Posuw XY', millPlunge:'Posuw Z', stepDownMm:'Krok w osi Z',
  drillFeed:'Posuw wiercenia Z', drillOverrunMm:'W głąb podkładu', millOverrunMm:'W głąb podkładu'
};

function ProcessEditor({controller, profile, kind, ask, onDone}) {
  const nav=useContext(ProfileNavigation);
  const legacy = profile && !profile.kind;
  const [travelPage,showTravel]=useState(false);
  const [name,setName] = useState(profile ? `${profile.name}${legacy ? ` · ${names[kind]}` : ''}` : '');
  const [values,setValues] = useState(() => ({
    ...(!profile&&mechanicalMotionDefaults),
    ...(kind==='outline' ? outlineEditorValues(profile?.values??{millFeed:40,millPlunge:20}) :
      {...initialProcessValues,drillDiameterMm:0,drillFeed:20,drillOverrunMm:.2,...profile?.values}),
  }));
  const [confirmed,setConfirmed] = useState(false), [error,setError] = useState(''), [busy,setBusy] = useState(false);
  const locked = busy || !controller.known.value || controller.active.value || !!controller.pending.value;
  const complete = profileValuesValid(values,kind) && basic[kind].every(key=>values[key]!=='' && values[key]!==undefined);
  useEffect(()=>()=>nav?.setDirty(false),[nav?.setDirty]);
  function update(next) { setValues(next); setConfirmed(false); setError(''); nav?.setDirty(true); }
  function change(key,value) { update(updateMechanical(values,key,value)); }
  const field = (key,label=captions[key]) => <PcbNumber key={key} name={key} label={label} value={values[key]} disabled={locked}
    presets={toolPresets[key]} prefix={`profile-${kind}`} onChange={value=>change(key,value)}/>;
  async function save(event) {
    event.preventDefault();
    if (locked || !confirmed || !complete) return;
    setBusy(true); setError('');
    const body = {name,kind,confirmedTools:true,
      values:Object.fromEntries(toolFieldKeys(kind,values).map(key=>[key,Number(values[key])]))};
    if (kind==='outline') Object.assign(body.values,{retention:values.retention,outlineDepthMode:'remaining'});
    if (values.rapidZ!==undefined) {
      for (const [key] of travelFields) body.values[key]=Number(values[key]);
    }
    if (profile && !legacy) Object.assign(body,{id:profile.id,expectedFingerprint:profile.fingerprint});
    try { await (controller.profileApi??flowApi)(controller,'/api/pcb-profiles/save',{method:'POST',body:JSON.stringify(body)}); onDone(); }
    catch(cause) { setError(friendlyError(cause.message)); }
    finally { setBusy(false); }
  }
  function remove(){
    ask('process_profile_delete',{name:profile.name,legacy,execute:async()=>{
      setError('');
      try {
        const result=await (controller.profileApi??flowApi)(controller,'/api/pcb-profiles/delete',{method:'POST',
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
  const motion={...mechanicalMotionDefaults,...values};
  return <form class="process-editor tool-editor" onSubmit={save}>
    <ProfileNameField id="process-profile-name" value={name} maxLength={60} required disabled={locked}
      placeholder={drilling?'Np. wiertła do PCB':'Np. frez płaski · FR4'}
      onInput={event=>{setName(event.currentTarget.value);nav?.setDirty(true);}}
      deleteButton={profile&&<ProfileDeleteButton disabled={locked} onClick={remove}/>}/>
    {legacy&&<p class="pcb-help">Zapis utworzy osobny profil. Starszy zestaw pozostanie dostępny.</p>}
    <ProfileMotionTabs workLabel={drilling?'Wiercenie':'Cięcie'} travel={travelPage} onChange={showTravel}/>
    <section hidden={travelPage} aria-labelledby="process-tool-title" onInvalidCapture={()=>showTravel(false)}>
      <div class="tool-section-title">
        <h3 id="process-tool-title">{drilling?'Parametry wiertła':'Frezowanie obrysu'}</h3>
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
    {!drilling&&<section class="tool-release" hidden={travelPage} aria-labelledby="process-release-title" onInvalidCapture={()=>showTravel(false)}>
      <div class="tool-section-title"><h3 id="process-release-title">Oddzielenie płytki</h3></div>
      <div class="tool-fields release-fields">
        <RetentionSelect id="profile-outline-retention" label="Sposób cięcia" value={values.retention} disabled={locked}
          onChange={value=>change('retention',value)}/>
        {values.retention!=='through'&&field('remainingMm',values.retention==='tabs'?'Grubość mostka':'Grubość warstwy')}
        {values.retention!=='skin'&&field('millOverrunMm')}
      </div>
      {values.retention==='tabs'&&<p class="pcb-help">Automatyczna szerokość mostków · {outlineDefault('tabWidthMm',values).toLocaleString('pl-PL')} mm. Na mostkach obowiązuje posuw roboczy Z.</p>}
      {values.retention==='through'&&<p class="pcb-help">Cięcie bez mostków wymaga osobnego potwierdzenia mocowania przy zleceniu.</p>}
    </section>}
    <section hidden={!travelPage} aria-labelledby="mechanical-travel-title">
      <div class="tool-section-title"><h3 id="mechanical-travel-title">{drilling?'Przejazdy między otworami':'Przejazdy między cięciami'}</h3></div>
      <div class="tool-fields mechanical-travel-fields">
        {travelFields.map(field=>{
          const [key,label]=field;
          const options=mechanicalChoices(field,motion);
          return <AppSelect key={key} id={kind+'-'+key} label={label} options={options} value={motion[key]}
            disabled={locked||options.length<2} onChange={v=>update(updateMechanical(motion,key,Number(v)))}/>;
        })}
      </div>
      {values.rapidZ===undefined
        ? <p class="pcb-help">Profil korzysta z ustawień stanowiska. Zmień dowolne pole przejazdów i zapisz profil, aby użyć pokazanych wartości.</p>
        : <p class="pcb-help">Przejazdy XY nad najwyższym punktem mapy Z. {values.approach
          ? 'Narzędzie zwalnia nad lokalną powierzchnią i wraca szybkim ruchem Z.'
          : 'Szybki ruch Z tylko przy podnoszeniu. Cały zjazd z posuwem roboczym Z.'}
          {values.rapidZ<=mechanicalPlunge(values)&&' Aby włączyć zwolnienie, zwiększ szybki ruch Z powyżej posuwu roboczego Z.'}</p>
      }
    </section>
    <div class="tool-review">
      <label class="cam-confirm"><input type="checkbox" checked={confirmed} disabled={locked}
        onChange={event=>setConfirmed(event.currentTarget.checked)}/>
        <span>{controller.cnc.value.preview?'Zapisuję przykładowe ustawienia tylko w podglądzie.':'Parametry odpowiadają mojemu narzędziu i mocowaniu.'}</span></label>
      {!complete&&<p class="pcb-help">{drilling?'Uzupełnij parametry wiercenia.':'Uzupełnij parametry obrysu.'}</p>}
      {error&&<p role="alert">{error}</p>}
      <ProfileFormActions onCancel={()=>onDone()} cancelDisabled={busy||!!controller.pending.value}
        disabled={locked||!name.trim()||!confirmed||!complete} saving={busy}/>
    </div>
  </form>;
}

export function PcbProfiles({controller,kind,ask}) {
  const nav=useContext(ProfileNavigation);
  const [store,setStore]=useState(null), [editing,setEditing]=useState(null), [error,setError]=useState('');
  async function refresh() {
    try {setStore(await (await (controller.profileApi??flowApi)(controller,'/api/pcb-profiles')).json());setError('');}
    catch(cause) {setError(cause.message);}
  }
  useEffect(()=>{refresh();},[]);
  const profiles=(store?.profiles||[]).filter(profile=>!profile.kind || profile.kind===kind);
  const showEditor=nav?nav.screen.id==='process-edit':!!editing;
  const summary=profile=>!profile.kind ? 'Starszy zestaw · utwórz osobną kopię' : kind==='drilling'
    ? profile.values.drillDiameterMm ? `Wiertło Ø${probeNumber(profile.values.drillDiameterMm)} mm` : 'Średnice według pliku PCB'
    : `Frez Ø${probeNumber(profile.values.millDiameterMm)} mm · ${{skin:'cienka warstwa',tabs:'mostki',through:'na wylot'}[profile.values.retention]}`;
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
    {!showEditor&&<div class="process-heading"><h2>Profile</h2>
      <button type="button" disabled={controller.active.value} onClick={()=>edit({})}>
        <IconPlus size={17}/>Nowy profil</button></div>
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

export function ProfileHub({controller,cnc,ask,kind,onKindChange}) {
  const nav=useContext(ProfileNavigation);
  const root=!nav||nav.screen.id===kind;
  const stage=toolStages.find(s=>s.id===kind);
  return <section class="profile-hub">
    {root&&<div class="profile-stage-picker">
      <div class="profile-stage-title">
        <h2>Etap obróbki</h2>
      </div>
      <div role="group" aria-label="Etap obróbki" class="profile-stage-choices">
        {toolStages.map(({id,label,tool,icon:Icon})=><button type="button" key={id}
          aria-pressed={kind===id} onClick={()=>onKindChange(id)}>
          <Icon size={28} stroke={1.7} aria-hidden="true"/>
          <span><strong>{label}</strong><small>{tool}</small></span>
          {kind===id&&<IconCheck class="stage-check" size={16} aria-hidden="true"/>}
        </button>)}
      </div>
    </div>}
    {stage&&<p class="profile-stage-context">{stage.label} · {stage.tool}</p>}
    {kind==='isolation'?
      <ProfilePanel controller={controller} cnc={cnc} ask={ask}/>:
      <PcbProfiles key={kind} controller={controller} kind={kind} ask={ask}/>}
  </section>;
}
