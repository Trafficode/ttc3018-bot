// Only a checked preset within the reported axis limit can generate a jog.
export const jogSteps = [.1, 1, 10, 20];

export function jogAllowed(distance, axis, limits) {
  return jogSteps.includes(distance) && Number.isFinite(limits?.[axis]) && distance<=limits[axis];
}

// Preserve an existing non-preset station value until explicitly changed.
function choices(presets, current, format) {
  const values = presets.includes(current) ? presets : [...presets, current].sort((a,b)=>a-b);
  return values.map(value=>({value,label:format(value)}));
}

const feeds = [1,5,10,20,25,50,75,100,150,200,250,300];
const powers = [100,200,300,400,500,600,700,800,900,1000];
const validFeed = value => Number.isFinite(value) && value>=1 && value<=300;

export function jogFeedOptions(feed) {
  const value=Number(feed);
  return choices(feeds, validFeed(value)?value:300, n=>String(n).replace('.',',')+' mm/min');
}

export function spindleOptions(power) {
  const value=Number(power);
  return choices(powers, Number.isInteger(value)&&value>=1&&value<=1000?value:300,
    n=>(n/10).toLocaleString('pl-PL')+'% · S'+n);
}

export function jogCommand(axis, direction, distance, limits, feed) {
  if (!['X','Y','Z'].includes(axis) || ![1,-1].includes(direction) ||
      !jogAllowed(distance,axis,limits) ||
      !validFeed(Number(feed))) return null;
  return {action:'jog',axis,distance:distance*direction,feed:Number(feed)};
}
