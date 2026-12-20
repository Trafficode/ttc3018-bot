import {useRef,useState} from 'preact/hooks';
import {IconArrowDown,IconArrowLeft,IconArrowRight,IconArrowUp,IconPlayerStop,IconAdjustments} from '@tabler/icons-preact';
import {jogStep, jogAllowed} from './jog.js';
import './jog.css';
import {ParameterField} from './ParameterField.jsx';
import {MobileRow,MobileSheet} from './MobileSheet.jsx';
import {HelpNotes} from './FieldHelp.jsx';

export function JogPanel({controller, cnc, step, onStep, customStep, onCustomStep, feed, onFeed, mobile=false, positions}) {
  const steps = useRef(null);
  const customInput = useRef(null);
  const [draft,setDraft]=useState(null);
  const [settings,setSettings]=useState(false);
  const distance = jogStep(step, customStep);
  const limits = cnc.jog_limits_mm || {X:10, Y:10, Z:10};
  const validFeed = String(feed).trim() !== '' && Number.isFinite(Number(feed)) && Number(feed) >= 1 && Number(feed) <= 300;
  const allowed = axis => controller.manualReady.value && validFeed && jogAllowed(distance, axis, limits);
  function move(axis, direction) {
    if (!allowed(axis)) return;
    // A native radio can change before Preact has rendered the new distance.
    const checked = steps.current?.querySelector('input:checked');
    if (checked?.value !== String(step) || (step === 'custom' && customInput.current?.value !== customStep)) {
      controller.error('Wybrany krok nie jest jeszcze gotowy. Polecenie ruchu nie zostało wysłane.');
      return;
    }
    controller.send({action:'jog', axis, distance:distance*direction, feed:Number(feed)});
  }
  const customField=<label class="custom-jog" for="jog-custom-step">Własny krok · mm
    <input ref={customInput} id="jog-custom-step" type="text" inputMode="decimal" autoComplete="off" placeholder="np. 2,5"
      value={draft?.text??customStep} aria-invalid={step === 'custom' && distance === null}
      onInput={event=>setDraft({text:event.currentTarget.value,commit:draft?.commit??onCustomStep})}
      onBlur={()=>{if(draft){setDraft(null);draft.commit(draft.text);}}}/>
  </label>;
  const feedField=<ParameterField id="jog-feed" commitOnBlur label="Prędkość ruchu · mm/min" value={feed} onChange={onFeed}
    options={[10,25,50,75,100,150,200,250,300]} min={1} max={300} help="Prędkość ręcznego przesuwania osi. Domyślnie 300 mm/min."/>;
  const hint=<p id="jog-custom-hint" class="hint" role="status">Wybrany krok: <strong>{distance === null ? 'wpisz poprawną wartość' : `${distance.toLocaleString('pl-PL',{maximumFractionDigits:6})} mm`}</strong>. Wpisanie wartości nie porusza osi.</p>;
  const limitHint=<p class="hint">Maks. pojedynczy krok: X {limits.X}, Y {limits.Y}, Z {limits.Z} mm. Bez krańcówek pilnuj rzeczywistego zakresu.</p>;
  const cancel=<button type="button" id="cancel-jog" class="stop" disabled={!controller.known.value || !cnc.connected || controller.active.value}
    onClick={() => controller.send({action:'jog_cancel'},true)}><IconPlayerStop size={17}/>{mobile?'Przerwij':'Przerwij ruch'}</button>;
  const axisButton=(axis,direction,Arrow,position)=>{
    const label=`${axis} ${direction>0?'+':'−'}`;
    return <button type="button" class={position} aria-label={label} disabled={!allowed(axis)} onClick={()=>move(axis,direction)}>
      {mobile&&<Arrow size={20} aria-hidden="true"/>}<span>{label}</span>
    </button>;
  };
  const jogging=cnc.state==='Jog'||controller.pending.value==='jog';
  return <>{mobile?<div class="mobile-move-heading"><h2>Ruch</h2>{jogging&&cancel}</div>:<h2>Ręczne przesuwanie</h2>}
    {positions}<fieldset class="jog-fieldset" disabled={!controller.manualReady.value}>
    <div class="motion-settings">
      <div>
        <label id="jog-step-label">Krok</label>
        <div class="step-options" ref={steps} role="radiogroup" aria-labelledby="jog-step-label">
          {[.1,1,10,'custom'].map(value => <label key={value}>
            <input type="radio" name="jog-step" value={value} checked={step === value} onChange={() => {
              onStep(value);
              if(mobile&&value==='custom')setSettings(true);
            }}/>
            <span>{value==='custom'
              ? mobile&&step==='custom'&&distance!==null?`${distance.toLocaleString('pl-PL',{maximumFractionDigits:3})} mm`:mobile?'Inny':'Własny'
              : `${String(value).replace('.',',')} mm`}</span>
          </label>)}
        </div>
        {!mobile&&customField}
      </div>
      {!mobile&&feedField}
    </div>
    {!mobile&&hint}
    <div class="jog-controls">
      <div class="xy-pad">
        {axisButton('Y',1,IconArrowUp,'up')}{axisButton('X',-1,IconArrowLeft,'left')}<span>X / Y</span>
        {axisButton('X',1,IconArrowRight,'right')}{axisButton('Y',-1,IconArrowDown,'down')}
      </div>
      <div class="z-pad">{axisButton('Z',1,IconArrowUp)}<span>Oś Z</span>{axisButton('Z',-1,IconArrowDown)}</div>
    </div>
    </fieldset>
    {mobile?<><MobileRow label="Ustawienia ruchu" icon={IconAdjustments} value={step==='custom'&&distance===null?'Ustaw krok':validFeed?`${feed} mm/min`:undefined}
      expanded={settings} onClick={()=>setSettings(true)}/>
      <MobileSheet title="Ustawienia ruchu" open={settings} onClose={()=>setSettings(false)}>
        <fieldset disabled={!controller.manualReady.value}>{customField}{feedField}</fieldset>
        {hint}<HelpNotes id="jog-limit-guide" label="Limity ruchu">{limitHint}</HelpNotes>
      </MobileSheet>
    </>:<>{cancel}{limitHint}</>}
  </>;
}
