import {useEffect, useState} from 'preact/hooks';
import {probeSettings,travelChoices,probeNumber,mapReach} from './probe-settings.js';
import {AppSelect} from './AppSelect.jsx';
import {MobileSheet} from './MobileSheet.jsx';
import {IconChevronDown} from '@tabler/icons-preact';
import './probe-settings.css';

const groups = [
  ['Sondowanie Z', [
    ['max_descent_mm','max','Limit pierwszego zjazdu','mm',.1,10,'any',
      'Zakres szukania styku po zmianie narzędzia.'],
    ['z_feed_mm_min','z-feed','Posuw sondowania Z','mm/min',10,60,1,
      'Prędkość zjazdu do styku z miedzią.'],
  ]],
  ['Przejazdy między punktami', [
    ['map_clearance_mm','height','Wysokość przejazdu','mm',.5,1.2,'any',
      'Prześwit liczony od ostatniego zmierzonego punktu.'],
    ['map_travel_mm_min','travel','Podnoszenie Z i ruch XY','mm/min',25,300,1,
      'Wspólny posuw do kolejnego punktu.'],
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
const formValues = settings => Object.fromEntries(fields.map(([key])=>[key,String(settings[key]).replace('.',',')]));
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
  const dirty=!!edited&&fields.some(([key])=>values[key]!==settings[key]);
  const reach=mapReach(values.map_clearance_mm);
  const conflict=dirty&&edited.revision!==settings.revision;
  const locked=saving||!settings.revision||!controller.connectReady.value;
  const canSave=!locked&&!invalid&&!reversedTolerance&&!conflict&&(dirty||settings.error);
  function edit(changes){
    controller.probeSettingsError.value='';
    setEdited(previous=>({revision:previous?.revision??settings.revision,values:{...(previous?.values||formValues(settings)),...changes}}));
  }
  function travelField(key,id,unit){
    const options=travelChoices(key,values,settings,unit);
    if(!options)return null;
    return <AppSelect id={id} labelledBy={id+'-label'} value={String(values[key])}
      disabled={locked||options.length===1} options={options} onChange={next=>edit({[key]:next})}/>;
  }
  async function save(event){
    event.preventDefault();
    if(!canSave)return;
    setSaving(true);
    try{
      if(await controller.send({action:'probe_settings_save',revision:settings.revision,...values}))setEdited(null);
    }finally{setSaving(false);}
  }
  const fieldsFor=(title,items,index)=><fieldset key={title} id={index===0?'probe-settings-z':undefined}
      tabIndex={index===0?-1:undefined} disabled={locked}>
        <legend>{title}</legend>
        <div class="probe-settings-fields">
          {items.map(([key,id,label,unit,min,max,step,help])=><div class="probe-setting" key={key}>
            <label id={`probe-setting-${id}-label`} for={`probe-setting-${id}`}>{label}</label>
            {travelField(key,`probe-setting-${id}`,unit)??<div class="probe-setting-input"><input id={`probe-setting-${id}`} type="text"
              inputMode={step==='any'?'decimal':'numeric'} aria-invalid={invalid?.[0]===key||
                (reversedTolerance&&['z_comp_min_tolerance_mm','z_comp_max_tolerance_mm'].includes(key))}
              required value={draft[key]} aria-describedby={mobile?undefined:`probe-setting-${id}-hint`}
              onInput={event=>edit({[key]:event.currentTarget.value})}/><span>{unit}</span></div>}
            {!mobile&&<small id={`probe-setting-${id}-hint`}>{help}</small>}
          </div>)}
        </div>
        {index===1&&<p class="probe-settings-caption" aria-live="polite">
          {mobile?'Prześwit liczony od ostatniego pomiaru. ':''}Zjazd do {probeNumber(reach.travel)} mm pozwala wykryć spadek do <strong>{probeNumber(reach.drop)} mm</strong>.
        </p>}
        {mobile&&index===2&&<p class="probe-settings-caption">Kompensacja podczas frezowania ścieżek. Wartość 0 mm wyłącza dolny limit.</p>}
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
      {groups.slice(0,2).map(([title,items],index)=>fieldsFor(title,items,index))}
      <details class="clear-disclosure probe-advanced">
        <summary>Zaawansowane <span>Kompensacja Z</span><IconChevronDown size={18} aria-hidden="true"/></summary>
        {fieldsFor(...groups[2],2)}
      </details>
      {settings.error&&<p class="field-error" role="alert">Nie udało się odczytać ustawień. Sprawdź wartości i zapisz je ponownie.</p>}
      {controller.probeSettingsError.value&&<p class="field-error" role="alert">{controller.probeSettingsError.value}</p>}
      {!mobile&&footer}
    </form>
  </div>;
  return mobile?<MobileSheet id="tool-settings" title="Ustawienia" open={open} onClose={onClose} scrollable
    pageKey={focusProbe?'probe':'settings'} initialSelector={focusProbe?'#probe-settings-z':undefined}
    footer={open&&footer}>{open&&form}</MobileSheet>:form;
}
