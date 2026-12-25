export function probeSettings(cnc) {
  return {map_clearance_mm:1,map_travel_mm_min:cnc.probe_settings?.xy_feed_mm_min??100,
    max_descent_mm:10,xy_feed_mm_min:100,travel_clearance_mm:3,z_feed_mm_min:20,
    isolation_rapid_z:0,isolation_approach_mm:0,
    z_comp_min_segment_mm:0,z_comp_tolerance_percent:10,z_comp_min_tolerance_mm:0,z_comp_max_tolerance_mm:.005,
    tcp_auto_reconnect:true,tcp_auto_resume:false,...cnc.probe_settings};
}

export function probeDistanceLimit(cnc, localLimit=10) {
  return Math.min(probeSettings(cnc).max_descent_mm, localLimit);
}

export const probeNumber=value=>Number(value).toLocaleString('pl-PL',{maximumFractionDigits:4});

const travelRates=Array.from({length:12},(_,i)=>25*(i+1));
export function mapReach(height) {
  const drop=Math.round(Math.min(.4,1.4-height)*10000)/10000;
  return {drop,travel:Math.min(1.4,height+drop)};
}

const travelOptions={
  max_descent_mm:[.1,.2,.3,.4,.5,.75,1,1.5,2,2.5,3,4,5,6,7,8,9,10],
  z_feed_mm_min:[10,15,20,25,30,35,40,45,50,55,60],
  map_clearance_mm:[.5,.6,.7,.8,.9,1,1.1,1.2],
  map_travel_mm_min:travelRates,
  travel_clearance_mm:[...Array.from({length:11},(_,i)=>.5+i/4),4,5,6,8,10],
  xy_feed_mm_min:travelRates,
  isolation_rapid_z:[0,...travelRates,...Array.from({length:14},(_,i)=>350+50*i)],
  isolation_approach_mm:[0,.05,.1,.15,.2,.25,.3,.4,.5,.75,1],
};

export function travelChoices(key,values,saved,unit) {
  const options=travelOptions[key];
  if(!options)return null;
  const threshold=key==='isolation_approach_mm';
  // Keep the operator's previous custom clearance or XY feed selectable.
  const numbers=threshold?options.filter(n=>!n||(values.isolation_rapid_z>0&&n<values.travel_clearance_mm)):
    [...new Set([...options,saved[key]])].sort((a,b)=>a-b);
  return numbers.map(n=>({value:String(n),label:n?`${probeNumber(n)} ${unit}`:threshold?'Wyłączone':'Sterownik'}));
}
