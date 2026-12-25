import {useEffect, useMemo, useState} from 'preact/hooks';
import {IconCircuitCell,IconFolder,IconRefresh} from '@tabler/icons-preact';
import {flowApi} from './PcbFlow.jsx';
import {AppSelect} from './AppSelect.jsx';
import {toolStages} from './project-stages.js';
import {estimateRequest,planSeconds,planTime,totalTime} from './project-plan.js';
import {probeNumber} from './probe-settings.js';

export function BoardDrawing({geometry,slots=[]}) {
  const paths=useMemo(()=>geometry.copper.map(polygon=>polygon.map(ring=>
    'M'+ring.map(([x,y])=>x.toFixed(3)+' '+y.toFixed(3)).join('L')+'Z'
  ).join('')),[geometry]);
  const [x,y,right,top]=geometry.bounds;
  const width=right-x, height=top-y;
  return <svg viewBox={[x,y,width,height].join(' ')} aria-hidden="true">
    <g transform={`translate(0 ${y+top}) scale(1 -1)`}>
      <rect x={x} y={y} width={width} height={height} rx=".24" fill="#115351"/>
      {paths.map((d,i)=><path key={i} d={d} fill="#ffca70" fill-rule="evenodd"/>)}
      {[...geometry.holes,...geometry.mountingHoles].map(({point,diameterMm},i)=>
        <circle key={i} cx={point[0]} cy={point[1]} r={diameterMm/2} fill="#132733"/>)}
      {slots.map(({slotEnds:[[x1,y1],[x2,y2]],diameterMm},i)=>
        <line key={'slot-'+i} x1={x1} y1={y1} x2={x2} y2={y2}
          stroke="#132733" stroke-width={diameterMm} stroke-linecap="round"/>)}
    </g>
  </svg>;
}

export function useEstimate({controller,workspace,profile,capabilities,enabled},stage) {
  const tool=profile(stage);
  const [response,setResponse]=useState(null);
  const [attempt,setAttempt]=useState(0);
  const capability=capabilities[stage];
  const skipped=stage==='drilling'&&capability?.available===false&&capability.count===0&&
    capability.reason==='Projekt nie zawiera otworów THT.';
  const unavailable=capability?.available===false&&!skipped;
  const body=estimateRequest(workspace,stage,tool);
  const fetchTime=!!body&&enabled&&!skipped&&!unavailable;
  useEffect(()=>{
    if(!fetchTime)return;
    let cancelled=false,timer;
    async function poll(){
      try{
        const result=await (await flowApi(controller,'/api/pcb-projects/estimate',{method:'POST',body})).json();
        if(cancelled)return;
        if(result.pending)timer=setTimeout(poll,700);
        else setResponse({body,...result});
      }catch(error){
        if(!cancelled)setResponse({body,error:error.message});
      }
    }
    timer=setTimeout(poll,160);
    return ()=>{cancelled=true;clearTimeout(timer);};
  },[controller,body,fetchTime,attempt]);
  const result=response?.body===body?response:null;
  const cnc=controller.cnc.value;
  const zLimit=cnc.info?.find(line=>line.startsWith('$112='));
  const seconds=useMemo(()=>unavailable||skipped?null:planSeconds(result?.motions,stage,tool,cnc),
    [result,stage,body,unavailable,skipped,zLimit,cnc.probe_settings?.xy_feed_mm_min,
      cnc.probe_settings?.travel_clearance_mm,cnc.probe_settings?.isolation_rapid_z,
      cnc.probe_settings?.isolation_approach_mm]);
  const error=unavailable?capability.reason:result?.error;
  const pending=fetchTime&&!result;
  return {tool,seconds,skipped,error,pending,
    label:skipped?'Brak otworów':pending?'Przeliczanie…':planTime(seconds),
    retry:result?.error&&fetchTime?()=>{setResponse(null);setAttempt(n=>n+1);}:null};
}

export function projectName({project,builtin}){
  return builtin?project.name.replace(/^Demo CNC — (.)/,(_,c)=>c.toLocaleUpperCase('pl-PL')):project.name;
}

function projectOptions(projects){
  const names=projects.map(projectName);
  return projects.map(({id,project},i)=>({value:id,label:names.indexOf(names[i])===names.lastIndexOf(names[i])
    ?names[i]:names[i]+' · '+project.side+' · '+(project.revision||id.slice(0,7))}));
}

export function ProjectLibrary({controller,projects,source,activeStage,geometry,sourceError,workspace,
  capabilities,locked,saving,visible,onChoose,onPrepare,onRefresh,onManual,profile,available,onProfile,children}) {
  const timing={controller,workspace,profile,capabilities,enabled:visible&&!!source&&!!geometry&&
    controller.known.value&&!controller.active.value&&!controller.data.value?.cam_preparing};
  const rows=[useEstimate(timing,'isolation'),useEstimate(timing,'drilling'),useEstimate(timing,'outline')];
  const total=totalTime(rows);
  const recalculating=rows.some(row=>row.pending);
  const bounds=geometry?.bounds;
  const nominal=[!workspace?.thicknessMm&&'Laminat 1,5 mm (szacunek)',
    rows[0].tool&&!rows[0].tool.model&&'Nominalny frez V'].filter(Boolean).join(' · ');
  function select(value){
    if(value==='refresh')onRefresh();
    else if(value==='manual')onManual();
    else onChoose(value);
  }
  return <section class="project-dashboard" aria-labelledby="project-picker-title">
    <h2 id="project-picker-title">Projekt PCB</h2>
    <div class="project-picker">
      <AppSelect id="project-picker" labelledBy="project-picker-title" value={source?.id||''}
        options={[...projectOptions(projects),{value:'refresh',label:'Odśwież projekty'},
          {value:'manual',label:'Podgląd pliku NC'}]}
        disabled={locked} placeholder="Wybierz projekt…" onChange={select}/>
    </div>
    {children}
    {!source?<div class="project-empty">
      <IconFolder size={40} aria-hidden="true"/>
      <p>{projects.length?'Wybierz projekt, aby zobaczyć płytkę i plan obróbki.':'Prześlij projekt z Tractora lub zaimportuj plik NC.'}</p>
    </div>:<div class="project-overview">
      <figure class="board-plot" aria-label="Podgląd PCB">
        <figcaption><span>{source.project.side}</span>
          {bounds&&<span>{probeNumber(bounds[2]-bounds[0])} × {probeNumber(bounds[3]-bounds[1])} mm</span>}
        </figcaption>
        {geometry?<BoardDrawing geometry={geometry}/>:<div class="board-message">
          <IconCircuitCell size={36} aria-hidden="true"/>
          <span role="status">{sourceError||'Wczytywanie płytki…'}</span>
          {sourceError&&<button type="button" onClick={onRefresh}>Wczytaj ponownie</button>}
        </div>}
        {geometry&&nominal&&<small>{nominal}</small>}
      </figure>
      <section class="project-plan" aria-labelledby="plan-title">
        <h3 id="plan-title">Plan obróbki</h3>
        {toolStages.map(({id,label,icon:Icon},index)=>{
          const {tool,skipped,pending,error,retry,label:time}=rows[index];
          const options=available(id).map(p=>({value:p.id,label:p.name}));
          return <div key={id} class="plan-row">
            <Icon size={28} aria-hidden="true"/>
            <div class="plan-line"><strong id={'plan-label-'+id}>{label}</strong>
              <span class={pending||skipped?'plan-state':''} aria-live="polite">{time}</span>
            </div>
            <AppSelect id={'plan-'+id} labelledBy={'plan-label-'+id} value={tool?.id||''}
              disabled={locked||skipped} options={options} placeholder={options.length?'Wybierz profil…':'Brak profilu'}
              confirmSelection={!workspace?.profiles?.[id]}
              onChange={value=>onProfile(id,value)}/>
            {error&&<div class="plan-error" role="status">{error}
              {retry&&<button type="button" aria-label={'Przelicz ponownie · '+label} onClick={retry}><IconRefresh size={16}/></button>}
            </div>}
          </div>;
        })}
        <div class="plan-line plan-sum" aria-live="polite" title="Czas pracy narzędzi bez pomiarów Z i wymiany narzędzi">
          <strong>Łącznie</strong><strong class={recalculating?'plan-state':''}>{recalculating?'Przeliczanie…':planTime(total)}</strong>
        </div>
        <button type="button" class="plan-prepare" disabled={saving} onClick={onPrepare}>
          {activeStage?'Pokaż trwający etap':'Przygotuj PCB'}
        </button>
      </section>
    </div>}
  </section>;
}
