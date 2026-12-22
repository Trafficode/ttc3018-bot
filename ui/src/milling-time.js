const defaultRapidZ = 300;

export function isolationComparison(report, limits, info, startXY) {
  const opt = report?.optimization;
  if (!opt || !report.checks?.passed || !report.millingMotion || !opt.beforeMotion) return null;
  const time = motion => formatMillingTime(millingSeconds(motion, limits, info, {startXY}));
  const pair = key => [opt.beforeMotion[key], report.millingMotion[key]]
    .map(n => n.toLocaleString('pl-PL', {maximumFractionDigits: 1})).join(' → ');
  return {
    commands: [opt.beforeCommands, report.commands].map(n => n.toLocaleString('pl-PL')).join(' → '),
    before: time(opt.beforeMotion), after: time(report.millingMotion),
    ...(Number.isFinite(opt.beforeMotion.cuttingMm) && Number.isFinite(report.millingMotion.cuttingMm)
      ? {distance: pair('cuttingMm'), entries: pair('entries'),
         shared: (opt.commonLineMm || 0).toLocaleString('pl-PL', {maximumFractionDigits: 1})}
      : {}),
    groundToEdge: opt.groundToEdge,
    tolerance: opt.simplifyMm ? opt.simplifyMm.toLocaleString('pl-PL',{maximumFractionDigits:4}) : null,
  };
}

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

export function projectTime(seconds) {
  if (!Number.isFinite(seconds) || seconds <= 0) return null;
  if (seconds < 60) return '< 1 min';
  const minutes = Math.round(seconds / 60);
  const h = Math.floor(minutes / 60), m = minutes % 60;
  return [h && `${h} godz.`, m && `${m} min`].filter(Boolean).join(' ');
}

export function stageEstimate({sd, live, previewSeconds}) {
  const total = projectTime(sd?.active ? sd.estimatedSeconds ?? previewSeconds : previewSeconds);
  const progress = sd?.active && live && !sd.finishSignalAt &&
    (sd.phase === 'running' || (sd.finishedFiles > 0 && ['between','waiting','uploading','upload_failed'].includes(sd.phase)));
  const remaining = progress ? projectTime(sd.remainingSeconds) : null;
  return {total, remaining};
}
