const defaultRapidZ = 300;

export function millingSeconds(motion, limits, info = [], {approach, startXY} = {}) {
  if (!motion) return null;
  const clearance = limits.travel_clearance_mm;
  const fromZ = Math.min(clearance, approach ?? clearance);
  const zSetting = info.find(line => line.startsWith('$112='));
  const configuredRapidZ = Number(zSetting?.slice(5));
  const rapidZ = configuredRapidZ > 0 ? configuredRapidZ : defaultRapidZ;
  const rapidZDistance = motion.fixedRapidZMm + motion.entries * (2 * clearance - fromZ)
    + (motion.stops ?? 0) * 2 * Math.abs(clearance - 2);
  const firstTravel = startXY && motion.firstXY
    ? Math.hypot(startXY[0] - motion.firstXY[0], startXY[1] - motion.firstXY[1]) : 0;
  return motion.fixedSeconds + fromZ * motion.entrySecondsPerMm
    + 60 * ((firstTravel + motion.xyTravelMm) / limits.xy_feed_mm_min + rapidZDistance / rapidZ);
}

export function formatMillingTime(seconds) {
  if (!Number.isFinite(seconds)) return null;
  const total = Math.round(seconds);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor(total / 60) % 60;
  const remainder = total % 60;
  return [hours ? `${hours} godz.` : '', minutes ? `${minutes} min` : '',
    remainder || total === 0 ? `${remainder} s` : ''].filter(Boolean).join(' ');
}
