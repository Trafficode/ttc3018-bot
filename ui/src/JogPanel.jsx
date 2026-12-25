import {useRef} from 'preact/hooks';
import {IconArrowDown,IconArrowLeft,IconArrowRight,IconArrowUp,IconPlayerStop,IconPlayerPlay,IconGauge,IconRotateClockwise} from '@tabler/icons-preact';
import {jogSteps, jogCommand, jogFeedOptions, spindleOptions} from './jog.js';
import './jog.css';
import {AppSelect} from './AppSelect.jsx';

export function JogPanel({controller, cnc, step, onStep, feed, onFeed,
  power, onPower, powerValid, onStartSpindle, mobile=false, positions}) {
  const steps = useRef(null);
  const limits = cnc.jog_limits_mm || {X:10, Y:10, Z:10};
  const ready = !cnc.preview && controller.manualReady.value;
  const editable = ready || (cnc.preview && controller.known.value && !controller.active.value &&
    !controller.pending.value && !controller.data.value?.cam_preparing);
  function move(command) {
    if (!command || cnc.preview || !controller.manualReady.value) return;
    // A native radio can change before Preact has rendered the new distance.
    const checked = steps.current?.querySelector('input:checked');
    if (checked?.value !== String(step)) {
      controller.error('Wybrany krok nie jest jeszcze gotowy. Polecenie ruchu nie zostało wysłane.');
      return;
    }
    controller.send(command);
  }
  const limitHint=<p class="hint">Maksymalny krok w mm · X {limits.X} · Y {limits.Y} · Z {limits.Z}. Bez krańcówek pilnuj zakresu osi.</p>;
  const cancel=<button type="button" id="cancel-jog" class="stop" disabled={cnc.preview || !controller.known.value || !cnc.connected || controller.active.value}
    onClick={() => controller.send({action:'jog_cancel'},true)}><IconPlayerStop size={17}/>{mobile?'Przerwij':'Przerwij ruch'}</button>;
  const axisButton=(axis,direction,Arrow,position)=>{
    const label=`${axis} ${direction>0?'+':'−'}`;
    const command=jogCommand(axis,direction,step,limits,feed);
    return <button type="button" class={position} aria-label={label} disabled={!ready||!command} onClick={()=>move(command)}>
      <Arrow size={20} aria-hidden="true"/><span>{label}</span>
    </button>;
  };
  const jogging=cnc.state==='Jog'||controller.pending.value==='jog';
  return <>
    <div class="move-heading"><h2>{mobile?'Ruch':'Ręczne przesuwanie'}</h2>
      {(!mobile||jogging)&&cancel}
    </div>
    {positions}
    <fieldset class="jog-fieldset" disabled={!editable}>
      <div class="motion-settings">
        <div>
          <label id="jog-step-label">{!jogSteps.includes(step)?'Wybierz krok':step>limits.Z?'Krok · tylko X/Y':'Krok'}</label>
          <div class="step-options" ref={steps} role="radiogroup" aria-labelledby="jog-step-label">
            {jogSteps.map(value => <label key={value}>
              <input type="radio" name="jog-step" value={value} checked={step===value}
                onChange={()=>onStep(value)}/>
              <span>{String(value).replace('.',',')} mm</span>
            </label>)}
          </div>
        </div>
      </div>
    </fieldset>
    <div class="jog-controls">
      <div class="xy-pad">
        {axisButton('Y',1,IconArrowUp,'up')}{axisButton('X',-1,IconArrowLeft,'left')}<span>X / Y</span>
        {axisButton('X',1,IconArrowRight,'right')}{axisButton('Y',-1,IconArrowDown,'down')}
      </div>
      <div class="z-pad">{axisButton('Z',1,IconArrowUp)}<span>Oś Z</span>{axisButton('Z',-1,IconArrowDown)}</div>
    </div>
    <div class="manual-speeds">
      <AppSelect id="jog-feed" label={<><IconGauge size={18} aria-hidden="true"/>Posuw osi</>} value={feed} options={jogFeedOptions(feed)}
        disabled={!editable} onChange={onFeed}/>
      <AppSelect id="spindle-power" label={<><IconRotateClockwise size={18} aria-hidden="true"/>Wrzeciono</>} value={power} options={spindleOptions(power)}
        disabled={!editable} onChange={onPower}/>
    </div>
    <div class="manual-spindle" role="group" aria-label="Sterowanie wrzecionem">
      <button type="button" class="primary" aria-label="Włącz wrzeciono" disabled={!ready||!powerValid} onClick={onStartSpindle}>
        <IconPlayerPlay size={18} aria-hidden="true"/>Włącz
      </button>
      <button type="button" class="stop" aria-label="Wyłącz wrzeciono" disabled={!ready}
        onClick={()=>controller.send({action:'spindle_off'})}>
        <IconPlayerStop size={18} aria-hidden="true"/>Wyłącz
      </button>
    </div>
    {!mobile&&limitHint}
  </>;
}
