import {ParameterField} from './ParameterField.jsx';
import {fineDepthPresets} from './pcb-fields.js';
import './finishing.css';

const settings=[
  ['maxWidthMm','Szerokość paska','mm',0,1,[0,.1,.15,.2,.3]],
  ['maxAreaMm2','Pole wyspy','mm²',0,10,[0,.1,.25,.5,1]],
  ['depthMm','Głębokość','mm',.01,.3,fineDepthPresets],
  ['passes','Przejazdy','',1,4,[1,2,3,4]],
  ['feed','Posuw XY','mm/min',1,300,[30,60,90,120]],
  ['plunge','Zagłębianie Z','mm/min',1,100,[10,20,30,40]]
];

function Setting({definition,value,disabled,onChange,help}){
  const [key,label,unit,min,max,options]=definition;
  return <ParameterField id={'finish-'+key} {...{label,value,disabled,min,max,options,help}}
    step={unit.startsWith('mm/')||!unit?1:.01} commitOnBlur
    format={v=>v===0?'Wyłączone':v.toLocaleString('pl-PL',{maximumFractionDigits:4})+' '+unit}
    onChange={v=>{if(v!=='')onChange(Number(v));}}/>;
}

export function Overcut({isolation,disabled,update,report}){
  return <div>
    <Setting definition={['overcutMm','Zakładka na styku','mm',0,1,[0,.1,.15,.2,.25,.3,.5]]}
      disabled={disabled} value={isolation.overcutMm??0} onChange={overcutMm=>update({overcutMm})}
      help="Frez pokonuje dodatkowy odcinek w istniejącym rowku na domknięciu lub styku torów. Zero wyłącza zakładkę."/>
    {!!isolation.overcutMm&&report&&<small>Zakładki w programie · {report.joins}</small>}
  </div>;
}

export function CleanupSettings({value,disabled,update,depth}){
  return <div class="cleanup-settings">
    <p class="project-hint">Dla zgodności z Tractorem ustaw tylko powierzchnię wyspy. Dodatkowy limit szerokości obejmuje też wąskie wyspy. Wartość 0 wyłącza dany limit. Przejazdy powtarzają tor na tej samej głębokości.</p>
    <div class="cleanup-fields">{settings.map(def=><Setting key={def[0]} definition={def}
      disabled={disabled} value={value[def[0]]} onChange={n=>update({cleanup:{...value,[def[0]]:n}})}/>)}</div>
    {depth&&<small>Głębokość maks. {depth.toLocaleString('pl-PL')} mm, w zakresie kalibracji frezu.</small>}
  </div>;
}
