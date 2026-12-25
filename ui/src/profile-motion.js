import {mechanicalMotionDefaults} from './mechanical-motion.js';
import {travelChoices} from './probe-settings.js';

const sequence=(start,end,step)=>Array.from({length:Math.round((end-start)/step)+1},(_,i)=>+(start+i*step).toFixed(4));
export const feeds=[1,5,...sequence(10,20,1),...sequence(25,300,5)];
export const plunges=feeds.filter(n=>n<=100);
export const delays=[0,.5,1,1.5,2,2.5,3,4,5,7,10,15];
export const distances=[.05,.1,.15,.2,.25,.3,.4,.5,.75,1,1.5,2,3,4,5];
export const powers=sequence(50,1000,50);
export const tips=sequence(.01,.5,.01);
export const angles=sequence(10,90,5);
const overrun=[...sequence(.05,1,.05),...sequence(1.25,5,.25)];
export const toolPresets={
  drillFeed:plunges,millPlunge:plunges,millFeed:feeds,
  drillDiameterMm:[0,...sequence(.3,4,.05)],millDiameterMm:sequence(.5,3,.05),
  drillOverrunMm:overrun,millOverrunMm:overrun,remainingMm:overrun.filter(n=>n<=3),
  stepDownMm:sequence(.02,.5,.01),
};

export function passTravel(plunge=20,spin_up=2) {
  const {travel,rapidZ,approach}=mechanicalMotionDefaults;
  return {travel_clearance_mm:3,xy_feed_mm_min:travel,isolation_rapid_z:rapidZ,
    isolation_approach_mm:approach,plunge:Number(plunge),spin_up};
}
export function firstPass(){
  return {depth:.1,feed:40,power:300,corner_feed:20,corner_distance_mm:.2,travel:passTravel()};
}
export function changeTravel(t,key,value) {
  const next={...t,[key]:Number(value)};
  if(next.isolation_approach_mm>=next.travel_clearance_mm||next.isolation_rapid_z<=next.plunge)
    next.isolation_approach_mm=0;
  return next;
}
export function travelOptions(key,t,unit) {
  if(key==='plunge')return [...new Set([...plunges,t.plunge])].sort((a,b)=>a-b)
    .map(value=>({value,label:value+' mm/min'}));
  return travelChoices(key,t,t,unit).filter(({value})=>{
    if(key==='isolation_rapid_z')return Number(value)>0;
    if(key==='isolation_approach_mm'&&Number(value))return t.isolation_rapid_z>t.plunge;
    return true;
  });
}
export function changeSpinUp(rows,value){
  return rows.map(row=>row.travel?{...row,travel:{...row.travel,spin_up:Number(value)}}:row);
}
