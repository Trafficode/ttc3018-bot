import {useState} from 'preact/hooks';
import {AppSelect} from './AppSelect.jsx';
import {FieldHelp} from './FieldHelp.jsx';
import {grooveMm} from './Profiles.jsx';
import './groove-calibration.css';

const tracksList=[{value:'1',label:'1 tor'},{value:'2',label:'2 tory'}];
const sources=[{value:'test',label:'Ostatni test'},{value:'manual',label:'Pomiar własny'}];
const mm=value=>Number.isFinite(value)?grooveMm(value)+' mm':'—';
const precise=value=>Number(value).toLocaleString('pl-PL',{minimumFractionDigits:2,maximumFractionDigits:5});

export function SavedCalibration({profile,observation,diameter,applied,clear,locked}){
  const measured=observation?.calibration_method==='groove'&&observation.groove_measurement;
  return <section class="groove-current" aria-label="Aktualna kalibracja">
    <div>
      <span>Aktualny rowek · 1 tor</span>
      <strong>{mm(diameter)}</strong>
      <small>{applied?measured?'Z pomiaru rowka':'Zapisana kalibracja':'Z geometrii frezu'}
        {Number.isFinite(profile.depth)&&` · głębokość ${precise(profile.depth)} mm`}</small>
      {measured&&measured.step_mm>0&&<small>Ostatni pomiar dwóch torów · {mm(measured.total_mm)}</small>}
    </div>
    {profile.model&&<button id="profile-clear-calibration" type="button" class="text-button"
      onClick={clear} disabled={locked||!Number.isFinite(profile.depth)}>Wyczyść kalibrację</button>}
    {profile.model&&!applied&&<p class="service-hint">Dla tego frezu lub głębokości wykonaj nowy pomiar przed obliczeniem CAM.</p>}
  </section>;
}

export function ProfileMeasurements({trial,profile,controller,locked,diameter,testSettings,overlapChoices}){
  const [source,setSource]=useState(trial?'test':'manual');
  const manual=source==='manual';
  return <div class="groove-editor">
    {trial&&<AppSelect id="profile-measure-source" label="Źródło pomiaru" value={source}
      options={sources} onChange={setSource}/>}
    <CalibrationForm key={source} trial={manual?null:trial} profile={profile} controller={controller}
      locked={locked} diameter={diameter} testSettings={testSettings} overlapChoices={overlapChoices}/>
  </div>;
}

function CalibrationForm({trial,profile,controller,locked,diameter,testSettings,overlapChoices}){
  const [tracks,setTracks]=useState(testSettings?.passes===2?2:1);
  const [overlap,setOverlap]=useState(testSettings?.overlap_percent||50);
  const [programmed,setProgrammed]=useState('');
  const [groove,setGroove]=useState('');
  const [continuous,setContinuous]=useState(false);
  const [attested,setAttested]=useState(false);
  const [error,setError]=useState('');
  const [saving,setSaving]=useState(false);
  const manual=!trial;
  const double=manual?tracks===2:trial.geometry.step_mm>0;
  const used=manual?(double&&programmed!==''?Number(programmed):diameter):trial.geometry.diameter_mm;
  const usedValid=Number.isFinite(used)&&used>=.001&&used<2;
  const step=manual?(double?used*(1-overlap/100):0):trial.geometry.step_mm;
  const total=Number(groove),single=total-step;
  const validNumber=total>=.01&&total<=3&&Math.abs(total*100-Math.round(total*100))<1e-7;
  const valid=usedValid&&validNumber&&single>step+1e-9&&single<2;
  const ready=valid&&(!double||continuous)&&attested&&!saving&&!locked;
  function reset(value=''){
    setGroove(value);
    setAttested(false);
    setContinuous(false);
    setError('');
  }
  async function save(event){
    event.preventDefault();
    if(!ready)return;
    setSaving(true);
    setError('');
    try{
      const saved=await controller.send({
        action:'profile_update',source:manual?'profile_measurement':'profile_test',confirmed:true,
        profile_id:profile.id,profile_fingerprint:profile.fingerprint,
        ...(manual?{passes:tracks,overlap_percent:double?overlap:0,
          ...(double&&programmed!==''?{used_diameter:used}:{})}:{trial_id:trial.trial_id}),
        calibration_method:'groove',measured_groove:total,groove_continuous:double&&continuous
      });
      if(!saved)setError(controller.profileError.value||'Nie zapisano kalibracji.');
      else reset();
    }finally{setSaving(false);}
  }
  return <form class="groove-form" noValidate onSubmit={save}>
    {manual?<div class="groove-options">
      <AppSelect id="profile-measure-tracks" label="Tory XY" value={String(tracks)} options={tracksList}
        disabled={saving} onChange={v=>{setTracks(Number(v));setProgrammed('');reset();}}/>
      {double&&<>
        <AppSelect id="profile-measure-overlap" label="Zakładka" value={String(overlap)} options={overlapChoices}
          disabled={saving} onChange={v=>{setOverlap(Number(v));reset();}}/>
        <div class="parameter-field">
          <div class="field-caption"><label for="profile-measure-diameter">Tor w CAM · mm</label>
            <FieldHelp id="profile-measure-diameter" label="Szerokość toru w CAM">Szerokość jednego toru przyjęta podczas generowania programu. Puste pole przyjmuje aktualną wartość z profilu.</FieldHelp>
          </div>
          <input id="profile-measure-diameter" type="number" inputMode="decimal" min=".001" max="1.99999" step="any"
            placeholder={Number.isFinite(diameter)?precise(diameter):''} value={programmed}
            disabled={saving} onInput={e=>{setProgrammed(e.currentTarget.value);reset();}}/>
        </div>
      </>}
    </div>:<small class="groove-test">{double?'2 tory':'1 tor'} · planowana szerokość {mm(used+step)}</small>}
    <div class="groove-value">
      <label class="parameter-field" for="profile-groove-measurement">{double?'Łączna szerokość rowka':'Zmierzona szerokość rowka'} · mm
        <input id="profile-groove-measurement" type="number" inputMode="decimal" min=".01" max="3" step=".01"
          required value={groove} disabled={saving} placeholder="0,00" aria-describedby="groove-hint"
          aria-invalid={groove!==''&&!valid} onInput={e=>reset(e.currentTarget.value)}/>
      </label>
      <div class="groove-result" aria-live="polite">
        <span>Po zapisie · 1 tor</span><strong>{valid?mm(single):'—'}</strong>
        {double&&usedValid&&<small>Odstęp torów · {precise(step)} mm</small>}
      </div>
    </div>
    <small id="groove-hint">Zmierz {double?'oba tory łącznie':'rowek'} na prostym odcinku z dokładnością do 0,01 mm.</small>
    {!usedValid?<p class="field-error" role="status">Szerokość toru w CAM musi wynosić co najmniej 0,001 mm i mniej niż 2 mm.</p>:
      groove!==''&&!valid&&<p class="field-error" role="status">{validNumber&&double&&single<=step+1e-9?
        'Tory nie zachodzą na siebie. Sprawdź szerokość rowka i ustawienia torów.':
        'Sprawdź pomiar. Podaj do dwóch miejsc po przecinku. Wynik dla jednego toru musi być mniejszy niż 2 mm.'}</p>}
    {double&&<label class="profile-confirm-measurement"><input type="checkbox" checked={continuous} disabled={saving||!valid}
      onChange={e=>{setContinuous(e.currentTarget.checked);setAttested(false);}}/>Oba tory tworzą jeden ciągły rowek.</label>}
    <label class="profile-confirm-measurement"><input type="checkbox" checked={attested} disabled={saving||!valid||(double&&!continuous)}
      onChange={e=>setAttested(e.currentTarget.checked)}/>{manual?'Potwierdzam pomiar przy ustawieniach tego profilu i wybranych torach XY.':'Potwierdzam pomiar rowka z tego testu.'}</label>
    {error&&<p class="field-error" role="alert">{error}</p>}
    <button class="primary" type="submit" disabled={!ready}>{saving?'Zapisywanie…':'Zapisz kalibrację'}</button>
  </form>;
}
