import {millingSeconds,projectTime} from './milling-time.js';
import {probeSettings} from './probe-settings.js';
import {estimateMotion} from './isolation-motion.js';

// Keep explicit project choices even when the profile needs attention.
// Only suggest a compatible drill when the project has no assignment.
export function projectProfile(options,saved,active,diameters) {
  if(saved&&saved!=='default')return options.find(p=>p.id===saved);
  const compatible=options.filter(p=>!diameters?.length||!p.values?.drillDiameterMm||
    diameters.every(d=>Math.abs(p.values.drillDiameterMm-d)<1e-6));
  return compatible.find(p=>p.id===active)||compatible[0]||options[0];
}

export function isolationOverlap(workspace,profile) {
  return profile?.isolation_overlap_percent??workspace?.overlap??0;
}

export function estimateRequest(workspace,stage,profile) {
  if(!workspace?.packageId||!profile)return null;
  return JSON.stringify({packageId:workspace.packageId,stage,profileId:profile.id,
    fingerprint:profile.fingerprint,settings:stage==='isolation'
      ?[isolationOverlap(workspace,profile),workspace.overcutMm]:workspace.thicknessMm??1.5});
}

// Compare the same geometry and motion settings as the offline PCB preview.
// Old recipes, separate outline passes and stops retain the NC timing model.
function continuousSeconds(motion,profile,info) {
  const rows=profile.cut_passes;
  if(!motion.strokes?.length||!rows?.length||!rows.every(row=>row.travel&&!row.stop_before))return null;
  const limit=Number(info.find(line=>line.startsWith('$112='))?.slice(5));
  const passes=rows.map(row=>{
    const t=row.travel;
    const cap=row.corner_feed===undefined?profile.corner_feed:row.corner_feed;
    return {feed:row.feed,depth:row.depth,cornerFeed:cap||0,
      distance:row.corner_distance_mm??profile.corner_distance_mm??.2,
      travel:t.xy_feed_mm_min,clearance:t.travel_clearance_mm,plunge:t.plunge,
      rapidZ:limit>0?Math.min(limit,t.isolation_rapid_z):t.isolation_rapid_z,
      approach:t.isolation_approach_mm};
  });
  const scenario={passes,spinUp:rows[0].travel.spin_up,acceleration:profile.motion?.acceleration??0,
    junction:profile.motion?.junction_deviation??.01};
  return estimateMotion(motion,passes[0].feed,scenario)?.total??null;
}

export function planSeconds(motions,stage,profile,cnc) {
  if(!motions?.length)return null;
  const limits=probeSettings(cnc);
  let total=0;
  for(const motion of motions){
    const continuous=stage==='isolation'?continuousSeconds(motion,profile,cnc.info||[]):null;
    const seconds=continuous??millingSeconds(motion,limits,cnc.info||[],{
      startXY:[0,0],isolation:stage==='isolation',toolValues:profile.values});
    if(!Number.isFinite(seconds)||seconds<=0)return null;
    total+=seconds;
  }
  return total;
}

export function totalTime(rows) {
  const stages=rows.filter(row=>!row.skipped);
  return stages.length&&stages.every(row=>Number.isFinite(row.seconds))
    ?stages.reduce((sum,row)=>sum+row.seconds,0):null;
}

export function planTime(seconds) {
  if(!Number.isFinite(seconds)||seconds<=0)return '—';
  return '≈ '+(seconds<60?Math.max(1,Math.round(seconds))+' s':projectTime(seconds));
}
