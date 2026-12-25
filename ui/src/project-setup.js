export function gridOption(x,y){
  const count=x*y;
  const unit=[2,3,4].includes(count%10)&&Math.floor(count/10)%10!==1?'punkty':'punktów';
  return {value:x+'x'+y,label:x+' × '+y+' · '+count+' '+unit};
}

export function gridOptions({columns,rows}){
  const sizes=Array.from({length:9},(_,i)=>gridOption(i+3,i+3));
  if(columns!==rows)sizes.push(gridOption(columns,rows));
  return sizes;
}

// Stock metadata and project CAM allow a connected idle controller.
// Active jobs, probes and unknown controller state stay locked.
export function canEditStock({known, active, busy, pending, cnc}) {
  return !!known && !active && !busy && !pending &&
    (!cnc.connected || (cnc.fresh === true && cnc.state === 'Idle'));
}

// Closing the board is a workspace action, never a substitute for Stop.
// Check the same setup again after the confirmation refresh.
export function projectCloseBlocker(controller,setupId,busy=false) {
  const cnc=controller.cnc.value, data=controller.data.value;
  if(!setupId||setupId!==data?.panel_workspace?.setupId)return 'Zmieniono płytkę. Sprawdź bieżący projekt.';
  if(cnc.project_recovery)return 'Najpierw dokończ etap lub usuń zapis w „Przerwany etap”.';
  if(controller.active.value||cnc.project_sd?.active)return 'Najpierw zatrzymaj pracę przyciskiem Stop.';
  if(!controller.connectReady.value||busy||data.cam_preparing)return 'Poczekaj na bezczynność frezarki.';
  return '';
}

export function interruptedProjectReady(controller,cycleId) {
  const cnc=controller.cnc.value,cycle=cnc.project_cycle;
  return !!cycleId&&controller.known.value&&cycle?.id===cycleId&&
    cycle.setupId===controller.data.value?.panel_workspace?.setupId&&
    cycle.phase==='stopped'&&!cycle.active&&!controller.active.value&&
    !cnc.project_sd?.active&&!controller.data.value.cam_preparing&&
    (!cnc.connected||cnc.fresh&&['Idle','Alarm'].includes(cnc.state));
}

// V2 package identities omit machining metadata. The source preview reads
// hash-checked THT records from that same ZIP, separately from mounting holes.
// CAM still checks the full inventory (including unsupported shapes) on prepare.
export function projectCapabilities(machining, source, error) {
  if (machining?.stages) return machining.stages;
  const holes=source?.holes;
  const usable=Array.isArray(holes) && holes.length>0 && holes.every(h =>
    Number.isFinite(h?.diameterMm) && h.diameterMm>0 &&
    Array.isArray(h.point) && h.point.length===2 && h.point.every(Number.isFinite));
  const drilling=usable && !error
    ? {available:true,count:holes.length,diametersMm:[...new Set(holes.map(h=>h.diameterMm))].sort((a,b)=>a-b)}
    : {available:false,reason:error?'Nie udało się odczytać otworów. Wczytaj podgląd ponownie.':
      !source?'Odczytywanie otworów THT…':'Brak danych otworów THT w tym projekcie. Sprawdź eksport z Tractora.'};
  return {isolation:{available:true},outline:{available:true},drilling};
}

export function projectProbeOptions(stage,measureOnly,grid,baseGrid) {
  if(stage==='isolation'){
    const counts={columns:grid.columns,rows:grid.rows};
    return measureOnly?{...counts,forProject:true}:{...counts,delivery:'sd'};
  }
  if(measureOnly||!baseGrid?.id||!['drilling','outline'].includes(stage))
    throw new Error('Najpierw wykonaj mapę Z w etapie „Ścieżki”.');
  return {delivery:'sd',baseMapId:baseGrid.id};
}

export function cleanupMapId(cnc, setupId, stage) {
  const {surface_map:map,job,project_datum:datum}=cnc;
  const flow=job?.pcb_flow, bounds=stage?.report?.boundsMm;
  if (!stage?.baseCamId || stage.state!=='ready' || stage.done || !map?.id ||
      !map.valid || map.state!=='completed' || map.mechanical || map.perimeterOnly ||
      map.completed!==map.total || !(map.completed>=9) ||
      !job?.id || job.state!=='completed' || job.id!==map.job_id ||
      flow?.kind!=='isolation' || flow.id!==stage.baseCamId ||
      !datum?.id || datum.setupId!==setupId || flow.projectSetupId!==setupId || flow.datumId!==datum.id)
    return null;
  return ['X','Y'].every(k=>map.area?.[k] && bounds?.[k] &&
    map.area[k][0]<=bounds[k][0] && map.area[k][1]>=bounds[k][1]) ? map.id : null;
}
