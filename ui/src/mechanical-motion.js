import {probeNumber as number, travelChoices} from './probe-settings.js';

export const mechanicalMotionDefaults = {travel:100, rapidZ:300, approach:0};
export const travelFields = [
  ['clearanceMm','Wysokość przejazdu','travel_clearance_mm','mm'],
  ['travel','Posuw XY nad płytką','xy_feed_mm_min','mm/min'],
  ['rapidZ','Szybki ruch Z','isolation_rapid_z','mm/min'],
  ['approach','Wysokość zwolnienia Z','isolation_approach_mm','mm'],
];

export function mechanicalLimits(v) {
  if (v?.rapidZ == null) return null;
  return Object.fromEntries(travelFields.map(([key,,setting])=>[setting,Number(v[key])]));
}

export function mechanicalPlunge(v) {
  return Number(v.outlineDepthMode==='remaining' ? v.millPlunge : v.drillFeed);
}

export function mechanicalChoices(field,v) {
  const [key,,setting,unit]=field;
  const limits=mechanicalLimits(v);
  return travelChoices(setting,limits,limits,unit).filter(({value})=>{
    if(key==='clearanceMm')return Number(value)>=1;
    if(key==='rapidZ')return Number(value)>0;
    if(key==='approach'&&Number(value))return v.rapidZ>mechanicalPlunge(v);
    return true;
  });
}

export function updateMechanical(v,key,value) {
  const next={...v,[key]:value};
  if(next.approach && (next.approach>=Number(next.clearanceMm)||next.rapidZ<=mechanicalPlunge(next)))next.approach=0;
  return next;
}

export function mechanicalSummary(v) {
  if(v?.rapidZ == null)return '';
  return 'Wysokość '+number(v.clearanceMm)+' mm · XY '+number(v.travel)+' mm/min · szybki Z '+
    number(v.rapidZ)+' mm/min · zagłębianie '+number(mechanicalPlunge(v))+' mm/min '+
    (v.approach?'od '+number(v.approach)+' mm nad lokalną powierzchnią z mapy Z':'od wysokości przejazdu');
}
