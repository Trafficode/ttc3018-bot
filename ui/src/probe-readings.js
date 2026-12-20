// Surface samples already contain contact Z minus the initial reference touch.
export function formatProbeDelta(value) {
  if(!Number.isFinite(value))return '—';
  const rounded=Math.round(value*1000)/1000;
  return (rounded>0?'+':rounded<0?'−':'')+Math.abs(rounded).toFixed(3).replace('.',',');
}

// The board preview can include the origin even when the final NC does not.
export function parkingProbePlan(area,position,parkAtZero) {
  if(!parkAtZero||!position||Math.abs(position[0])<=.002&&Math.abs(position[1])<=.002)return null;
  if(!area)return 'conditional';
  return ['X','Y'].every(axis=>area[axis][0]<=.0001&&area[axis][1]>=-.0001)?null:'planned';
}

export function projectProbeReadings(points,cnc,setupId,stageId,planParking=false) {
  const map=cnc.surface_map,cycle=cnc.project_cycle;
  const sameCycle=cycle?.setupId===setupId&&cycle?.stage===stageId&&
    (['probing','cutting','completed','measured','failed','stopped'].includes(cycle.phase)||cycle.phase?.startsWith('sd_'));
  const sameJob=cycle?.measureOnly?map?.job_id===null:
    !!cycle?.jobId&&map?.job_id===cycle.jobId&&cnc.job?.id===cycle.jobId;
  const near=(a,b)=>Math.abs(a-b)<.001;
  const parking=map?.points?.[0]?.parking===true;
  const grid=parking?map.points.slice(1):map?.points;
  const sameGrid=grid?.length===points.length&&points.every(p=>
    grid.some(q=>near(p.x,q.x)&&near(p.y,q.y)));
  const show=!!map?.id&&map.kind==='surface'&&sameCycle&&sameJob&&sameGrid;
  const ordered=(show?parking:planParking)
    ?[{x:0,y:0,parking:true,number:1},...points.map(p=>({...p,number:p.number+1}))]:points;
  return ordered.map(point=>{
    const sample=show?map.samples?.find(s=>!!s.parking===!!point.parking&&near(s.x,point.x)&&near(s.y,point.y)):null;
    return {...point,z:Number.isFinite(sample?.z)?sample.z:undefined};
  });
}
