import {useState} from 'preact/hooks';
import {AppSelect} from './AppSelect.jsx';
import {ParameterField} from './ParameterField.jsx';
import {ProfileMotionTabs} from './ProfileNavigation.jsx';
import {travelFields} from './mechanical-motion.js';
import {probeNumber} from './probe-settings.js';
import {changeTravel,distances,feeds,passTravel,powers,travelOptions} from './profile-motion.js';
import {fineDepthPresets} from './pcb-fields.js';

const depthChoices=[...fineDepthPresets,.025,.25,.3];
const mappedFields=[...travelFields,[null,'Posuw zagłębiania','plunge','mm/min']];

export function PassFields({id,row,disabled,edit,invalid,plunge,spinUp,station}) {
  const [travelPage,showTravel]=useState(false);
  const t=row.travel;
  const field=(key,label,options,min,max,unit,extra={})=><ParameterField
    id={id+'-'+key} label={label} value={row[key]} options={options} min={min} max={max} step="any"
    disabled={disabled} onChange={value=>edit(key,value)}
    format={value=>probeNumber(value)+' '+unit} {...extra}/>;
  return <>
    <ProfileMotionTabs travel={travelPage} onChange={showTravel}/>
    {!travelPage?<div class="profile-pass-fields">
      {field('feed','Posuw na prostych',feeds,1,300,'mm/min')}
      {field('corner_feed','Zakręty i łuki',feeds.filter(v=>v<=row.feed),1,Number(row.feed),'mm/min',{emptyLabel:'Jak na prostych'})}
      {field('corner_distance_mm','Zwolnij przed zakrętem',distances,.05,5,'mm')}
      {field('depth','Głębokość od miedzi',depthChoices,.001,.3,'mm',{format:v=>v.toLocaleString('pl-PL',{maximumFractionDigits:5})+' mm'})}
      {field('power','Wrzeciono',powers,1,1000,'%',{step:1,scale:.1,format:v=>probeNumber(v/10)+'%'})}
    </div>:t?<>
      <div class="profile-pass-fields">
        {mappedFields.map(([,label,key,unit])=>{
          const options=travelOptions(key,t,unit);
          return <AppSelect key={key} id={id+'-'+key} label={label} value={t[key]} options={options}
            disabled={disabled||options.length<2} onChange={value=>edit('travel',changeTravel(t,key,value))}/>;
        })}
      </div>
      <p class="pcb-help" aria-live="polite">Przejazdy XY nad najwyższym punktem mapy Z. {t.isolation_approach_mm
        ? 'Frez zwalnia do '+probeNumber(t.plunge)+' mm/min na wysokości '+probeNumber(t.isolation_approach_mm)+' mm nad lokalną powierzchnią.'
        : 'Szybki ruch Z tylko przy podnoszeniu. Cały zjazd z posuwem zagłębiania.'}
        {t.isolation_rapid_z<=t.plunge&&' Aby włączyć zwolnienie, zwiększ szybki ruch Z powyżej posuwu zagłębiania.'}</p>
    </>:<div class="station-travel">
      <strong>Ustawienia stanowiska</strong>
      <p>XY {station.xy_feed_mm_min} mm/min · wysokość {probeNumber(station.travel_clearance_mm)} mm · szybki Z {station.isolation_rapid_z?station.isolation_rapid_z+' mm/min':'ze sterownika'} · zagłębianie {plunge} mm/min.</p>
      {!disabled&&<button type="button" onClick={()=>edit('travel',passTravel(plunge,spinUp))}>Ustaw przejazdy w profilu</button>}
    </div>}
    {invalid&&<small class="field-error" role="status">Sprawdź posuw i odległość przed zakrętem.</small>}
    {row.stop_before&&<label class="profile-pass-wait"><input type="checkbox" checked disabled={disabled}
      onChange={()=>edit('stop_before',false)}/>Zatrzymanie przed przejazdem ze starszego profilu</label>}
  </>;
}
