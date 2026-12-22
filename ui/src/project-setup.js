// Stock metadata and project CAM allow a connected idle controller.
// Active jobs, probes and unknown controller state stay locked.
export function canEditStock({known, active, busy, pending, cnc}) {
  return !!known && !active && !busy && !pending &&
    (!cnc.connected || (cnc.fresh === true && cnc.state === 'Idle'));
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

export function projectActionLabel(delivery, reuseMapId) {
  if (delivery!=='sd') return 'Wykonaj etap';
  return reuseMapId?'Przygotuj SD':'Zmierz Z dla SD';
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
