import {ParameterField} from './ParameterField.jsx';
import './finishing.css';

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
