import {useEffect, useState} from 'preact/hooks';
import {probeSettings} from './probe-settings.js';
import {MobileSheet} from './MobileSheet.jsx';
import {HelpNotes} from './FieldHelp.jsx';
import './probe-settings.css';

const groups = [
  ['Sondowanie Z', [
    ['max_descent_mm','max','Maksymalny zjazd Z','mm',.1,10,'any',
      'Limit szukania zera Z, także w teście profilu. Pomiar pojedynczego punktu siatki jest ograniczony do 1,4 mm.'],
    ['z_feed_mm_min','z-feed','Posuw sondowania Z','mm/min',10,60,1,
      'Opuszczanie sondy przy pomiarze zera i punktów siatki.'],
  ]],
  ['Przejazdy nad materiałem', [
    ['travel_clearance_mm','height','Wysokość przejazdu','mm',0.5,10,'any',
      'Wspólny prześwit sondy, frezu i wiertła. Plik NC może przewidywać większą wysokość.'],
    ['xy_feed_mm_min','travel','Posuw przejazdu XY','mm/min',25,300,1,
      'Wspólny posuw między punktami pomiaru, ścieżkami i otworami.'],
  ]],
  ['Kompensacja Z', [
    ['z_comp_min_segment_mm','comp-segment','Min. długość odcinka','mm',0,10,'any',
      'Ogranicza podziały dodane przez mapę Z przy frezowaniu ścieżek. Wartość 0 wyłącza limit.'],
    ['z_comp_tolerance_percent','comp-percent','Tolerancja względem głębokości','%',.1,100,'any',
      'Tolerancja to ten procent głębokości przejazdu, ograniczony podanym minimum i maksimum.'],
    ['z_comp_min_tolerance_mm','comp-min','Min. tolerancja Z','mm',0,.020,'any',
      'Dolna granica dopuszczalnej odchyłki od mapy Z. Wartość 0 wyłącza dolną granicę.'],
    ['z_comp_max_tolerance_mm','comp-max','Maks. tolerancja Z','mm',.0001,.020,'any',
      'Górna granica dopuszczalnej odchyłki na całej długości odcinka.'],
  ]],
];
const fields = groups.flatMap(([,items]) => items);
const tcpFields = ['tcp_auto_reconnect','tcp_auto_resume'];
const formValues = settings => ({...Object.fromEntries(fields.map(([key]) => [key,String(settings[key]).replace('.',',')])),
  ...Object.fromEntries(tcpFields.map(key=>[key,settings[key]]))});
const parseNumber = text => /^(?:\d+(?:[.,]\d*)?|[.,]\d+)$/.test(text.trim()) ? Number(text.replace(',','.')) : NaN;

export function ProbeSettingsPanel({controller,cnc,mobile=false,open,onClose,focusProbe=false}) {
  const settings=probeSettings(cnc);
  const [edited,setEdited]=useState(null);
  const [saving,setSaving]=useState(false);
  useEffect(()=>{if(mobile&&!open)setEdited(null);},[mobile,open]);
  const draft=edited?.values||formValues(settings);
  const values=Object.fromEntries(fields.map(([key])=>[key,parseNumber(draft[key])]));
  const invalid=fields.find(([key,,,,min,max,step])=>!(values[key]>=min&&values[key]<=max)||
    (step===1&&!Number.isInteger(values[key])));
  const reversedTolerance=values.z_comp_min_tolerance_mm>values.z_comp_max_tolerance_mm;
  const dirty=!!edited&&(fields.some(([key])=>values[key]!==settings[key])||tcpFields.some(key=>draft[key]!==settings[key]));
  const conflict=dirty&&edited.revision!==settings.revision;
  const locked=saving||!settings.revision||!controller.connectReady.value;
  const canSave=!locked&&!invalid&&!reversedTolerance&&!conflict&&(dirty||settings.error);
  function edit(changes){
    controller.probeSettingsError.value='';
    setEdited(previous=>({revision:previous?.revision??settings.revision,values:{...(previous?.values||formValues(settings)),...changes}}));
  }
  async function save(event){
    event.preventDefault();
    if(!canSave)return;
    setSaving(true);
    try{
      if(await controller.send({action:'probe_settings_save',revision:settings.revision,...draft,...values}))setEdited(null);
    }finally{setSaving(false);}
  }
  const network=<fieldset disabled={locked}><legend>{mobile?'Połączenie Wi-Fi':'Połączenie CNC'}</legend>
    <div class="probe-network-options">
    <label class="profile-confirm-measurement">
      <input id="tcp-auto-reconnect" type="checkbox" checked={draft.tcp_auto_reconnect}
        onChange={event=>{const enabled=event.currentTarget.checked;
          edit({tcp_auto_reconnect:enabled,tcp_auto_resume:enabled&&draft.tcp_auto_resume});}}/>
      {mobile?'Ponawiaj połączenie':'Łącz ponownie przez TCP po utracie połączenia'}
    </label>
    <label class="profile-confirm-measurement">
      <input id="tcp-auto-resume" type="checkbox" checked={draft.tcp_auto_resume}
        disabled={!draft.tcp_auto_reconnect}
        onChange={event=>edit({tcp_auto_resume:event.currentTarget.checked})}/>
      {mobile?'Wznawiaj frezowanie ścieżek':'Wznawiaj frezowanie ścieżek po odzyskaniu TCP'}
    </label>
    </div>
    {mobile?<p class="probe-settings-caption">Do 10 prób co 2 s. Wznowienie przez RPi po potwierdzeniu pozycji między torami.</p>:
    <HelpNotes id="tcp-settings-guide" label="Zasady ponownego łączenia">
      <small>RPi podejmie do 10 prób, co 2 s. Wznowienie dotyczy zadań wysyłanych z RPi i wymaga potwierdzonej pozycji między torami.</small>
    </HelpNotes>}
  </fieldset>;
  const fieldsFor=(title,items,index)=><fieldset key={title} id={index===0?'probe-settings-z':undefined}
      tabIndex={index===0?-1:undefined} disabled={locked}>
        <legend>{title}</legend>
        <div class="probe-settings-fields">
          {items.map(([key,id,label,unit,min,max,step,help])=><div class="probe-setting" key={key}>
            <label for={`probe-setting-${id}`}>{label}</label>
            <div class="probe-setting-input"><input id={`probe-setting-${id}`} type="text"
              inputMode={step==='any'?'decimal':'numeric'} aria-invalid={invalid?.[0]===key||
                (reversedTolerance&&['z_comp_min_tolerance_mm','z_comp_max_tolerance_mm'].includes(key))}
              required value={draft[key]} aria-describedby={mobile?undefined:`probe-setting-${id}-hint`}
              onInput={event=>edit({[key]:event.currentTarget.value})}/><span>{unit}</span></div>
            {!mobile&&<small id={`probe-setting-${id}-hint`}>{help}</small>}
          </div>)}
        </div>
        {mobile&&<p class="probe-settings-caption">{[
          'Zjazd w punktach siatki do 1,4 mm.',
          'Plik NC może wymagać większego prześwitu.',
          'Dotyczy ścieżek. 0 mm wyłącza dolny limit długości lub tolerancji.',
        ][index]}</p>}
      </fieldset>;
  const footer=<div class="probe-settings-actions">
    <button class="primary" type="submit" form="probe-settings-form" disabled={!canSave}>
      {saving?'Zapisywanie…':mobile?'Zapisz zmiany':'Zapisz ustawienia'}
    </button>
    <small role="status">{!settings.revision?'Brak odczytu ustawień.':conflict?'Ustawienia zmieniono w innym panelu.':
      locked&&!saving?'Zapis dostępny, gdy CNC jest bezczynne.':invalid&&dirty?
        `${invalid[2]} · ${invalid[4].toLocaleString('pl-PL',{maximumFractionDigits:4})}–${invalid[5]} ${invalid[3]}${invalid[6]===1?' · liczba całkowita':''}`:
        reversedTolerance?'Min. tolerancja Z musi być mniejsza lub równa maksymalnej.':
        dirty?'Masz niezapisane zmiany.':''}</small>
    {conflict&&<button type="button" class="text-button" onClick={()=>setEdited(null)}>Wczytaj aktualne</button>}
  </div>;
  const form=<div class="probe-settings-panel">
    {!mobile&&<h2>Ustawienia stanowiska</h2>}
    <form id="probe-settings-form" onSubmit={save}>
      {groups.map(([title,items],index)=>fieldsFor(title,items,index))}
      {network}
      {!invalid&&values.max_descent_mm<1&&<p class="probe-settings-note">Przy limicie poniżej 1 mm sonda może nie dosięgnąć miedzi w punktach siatki.</p>}
      {settings.error&&<p class="field-error" role="alert">Nie udało się odczytać ustawień. Sprawdź wartości i zapisz je ponownie.</p>}
      {controller.probeSettingsError.value&&<p class="field-error" role="alert">{controller.probeSettingsError.value}</p>}
      {!mobile&&footer}
    </form>
  </div>;
  return mobile?<MobileSheet id="tool-settings" title="Ustawienia" open={open} onClose={onClose} scrollable
    pageKey={focusProbe?'probe':'settings'} initialSelector={focusProbe?'#probe-settings-z':undefined}
    footer={open&&footer}>{open&&form}</MobileSheet>:form;
}
