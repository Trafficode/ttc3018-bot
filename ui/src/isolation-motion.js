// Simulation and the profile editor use the same presets.
// Include the fine feed and depth presets from the TTC profile editor.
export const feedChoices = [1, 5, ...Array.from({ length: 11 }, (_, i) => 10 + i),
  ...Array.from({ length: 56 }, (_, i) => 25 + i * 5)];
const steps = Array.from({ length: 10 }, (_, i) => i + 1);
const travelRates = Array.from({ length: 12 }, (_, i) => 25 * (i + 1));
export const choices = {
  cornerFeed: [0, ...feedChoices],
  distance: [.05, .1, .15, .2, .25, .3, .4, .5, .75, 1, 1.5, 2, 3, 4, 5],
  plunge: feedChoices.filter(n => n <= 100),
  clearance: [...Array.from({ length: 11 }, (_, i) => .5 + i / 4), 4, 5, 6, 8, 10],
  approach: [0, .05, .1, .15, .2, .25, .3, .4, .5, .75, 1],
  depth: [.01, .02, .025, ...Array.from({ length: 18 }, (_, i) => (i + 3) / 100), .25, .3],
  levels: [1, 2, 3, 4],
  travel: travelRates,
  rapidZ: [...travelRates, ...Array.from({ length: 14 }, (_, i) => 350 + i * 50)],
  spinUp: [0, .5, 1, 1.5, 2, 2.5, 3, 4, 5, 7, 10, 15],
  acceleration: [0, ...steps],
  junction: steps.map(n => n / 1000),
};

// Keep the nominal TTC preview as the baseline, including the full-height plunge.
export const defaults = {
  cornerFeed: 20, distance: .2, plunge: 20, clearance: 3, approach: 0,
  depth: .1, levels: 1, travel: 100, rapidZ: 300, spinUp: 2,
  acceleration: 0, junction: .01,
};

export function approachChoices({ clearance, rapidZ, plunge }) {
  return choices.approach.filter(n => !n || (rapidZ > plunge && n < clearance));
}

export function readScenario(values) {
  const scenario = { ...defaults };
  for (const [name, options] of Object.entries(choices)) {
    if (options.includes(values?.[name])) scenario[name] = values[name];
  }
  // Never move the changeover closer to the surface to fit a smaller clearance.
  if (!approachChoices(scenario).includes(scenario.approach)) scenario.approach = 0;
  return validSchedule(values) ? { ...scenario, ...values } : scenario;
}

export function validSchedule(value) {
  const rows = value?.passes;
  return Array.isArray(rows) && rows.length >= 1 && rows.length <= 4
    && ['acceleration', 'spinUp', 'junction'].every(key => choices[key].includes(value[key]))
    && rows.every((row, i) => row && Number.isFinite(row.feed) && row.feed >= 1 && row.feed <= 300
      && Number.isFinite(row.depth) && row.depth >= .001 && row.depth <= .3
      && (!i || row.depth >= rows[i - 1].depth)
      && ['cornerFeed', 'distance', 'plunge', 'travel', 'rapidZ', 'clearance'].every(k => choices[k].includes(row[k]))
      && approachChoices(row).includes(row.approach))
    && rows.at(-1).depth >= .01;
}

// TTC exports unsplit strokes on its five-decimal XY grid, with arc and corner
// indices classified before rounding. Split only for pricing, never for geometry.
const unit = 100000;
function slowWindows(turns, positions, distance) {
  const windows = [];
  let end = 0;
  for (const pair of turns) {
    if (!Array.isArray(pair) || pair.length !== 2) return null;
    const [a, b] = pair;
    if (!Number.isInteger(a) || !Number.isInteger(b) || a < 0 || a > b || b >= positions.length) return null;
    const start = Math.max(end, positions[a] - distance);
    if (start >= positions[b]) continue;
    end = positions[b];
    // Merge overlapping approaches. A short link is never charged twice.
    if (windows.length && start <= windows.at(-1).end) windows.at(-1).end = end;
    else windows.push({ start, end });
  }
  return windows;
}

function cuttingMoves(stroke, feed, settings) {
  const { xy, turns } = stroke;
  if (!Array.isArray(xy) || xy.length < 4 || xy.length % 2 || !xy.every(Number.isSafeInteger)
      || !Array.isArray(turns)) return null;
  const positions = [0];
  const moves = [];
  for (let i = 2; i < xy.length; i += 2) {
    const dx = xy[i] - xy[i - 2], dy = xy[i + 1] - xy[i - 1];
    positions.push(positions.at(-1) + Math.hypot(dx, dy) / unit);
  }
  // With the cap off, real arcs still take time at the straight feed, but
  // there is no approach section to subtract from the preceding straight.
  const cap = Math.min(settings.cornerFeed || feed, feed);
  const windows = slowWindows(turns, positions, cap < feed ? settings.distance : 0);
  if (!windows || !positions.at(-1)) return null;
  let index = 0;
  for (let i = 1; i < positions.length; i++) {
    const start = positions[i - 1], end = positions[i];
    if (start === end) continue;
    const dx = (xy[2*i] - xy[2*i-2]) / unit / (end - start);
    const dy = (xy[2*i+1] - xy[2*i-1]) / unit / (end - start);
    while (windows[index]?.end <= start) index++;
    const window = windows[index];
    // Window ends are vertices. Only a start can split this segment.
    const add = (left, right) => {
      const mid = (left + right) / 2;
      const corner = window && mid >= window.start && mid < window.end;
      moves.push({ length: right - left, dx, dy, speed: (corner ? cap : feed) / 60,
        kind: corner ? 'corners' : 'straight' });
    };
    if (window && window.start > start + .0001 && window.start < end - .0001) {
      add(start, window.start);
      add(window.start, end);
    } else add(start, end);
  }
  return moves;
}

// Squared junction speed using the projected acceleration in the change
// of direction. Collinear feed changes carry speed, reversals stop.
function junctionLimit(a, b, acceleration, junction) {
  const cosine = Math.min(1, Math.max(-1, a.dx*b.dx + a.dy*b.dy));
  if (cosine > .99999999) return Infinity;
  const half = Math.sqrt((1 + cosine) / 2);
  const x = a.dx - b.dx, y = a.dy - b.dy;
  return acceleration * Math.hypot(x, y) / Math.max(Math.abs(x), Math.abs(y))
    * junction * half / (1 - half);
}

// Illustrate one isolated X-to-Y bend with enough straight track to reach
// the commanded feed. Actual path times use all neighbours, not this example.
export function rightAngle({ feed, cornerFeed, acceleration, junction, distance }) {
  if (!acceleration) return null;
  const approach = Math.min(feed, cornerFeed || feed) / 60;
  const limit = junctionLimit({dx: 1, dy: 0}, {dx: 0, dy: 1}, acceleration, junction);
  const speed = Math.min(approach, Math.sqrt(limit));
  const braking = ((feed / 60) ** 2 - speed ** 2) / (2 * acceleration);
  const toLimit = ((feed / 60) ** 2 - approach ** 2) / (2 * acceleration);
  return { speed: speed * 60, braking: toLimit > 0 ? Math.max(distance + toLimit, braking) : braking };
}

// Look ahead in both directions. Each continuous stroke starts and ends at
// rest, but the thousands of chords inside it are not thousands of stops.
function priceMoves(moves, settings, seconds, distances, repeat = 1) {
  const { acceleration, junction } = settings;
  const speeds = acceleration ? new Float64Array(moves.length + 1) : null;
  if (acceleration) {
    for (let i = 0; i < moves.length; i++) {
      const m = moves[i];
      m.accel = acceleration / Math.max(Math.abs(m.dx), Math.abs(m.dy));
      if (i) {
        const previous = moves[i - 1];
        speeds[i] = Math.min(m.speed ** 2, previous.speed ** 2,
          junctionLimit(previous, m, acceleration, junction),
          speeds[i - 1] + 2 * previous.accel * previous.length);
      }
    }
    for (let i = moves.length - 1; i > 0; i--) {
      speeds[i] = Math.min(speeds[i], speeds[i + 1] + 2 * moves[i].accel * moves[i].length);
    }
  }
  for (let i = 0; i < moves.length; i++) {
    const { length, speed, kind, accel } = moves[i];
    let time = length / speed;
    if (acceleration) {
      const entry = Math.sqrt(speeds[i]), exit = Math.sqrt(speeds[i + 1]);
      const peak = Math.min(speed, Math.sqrt(accel * length + (speeds[i] + speeds[i + 1]) / 2));
      const ramps = (2 * peak ** 2 - speeds[i] - speeds[i + 1]) / (2 * accel);
      time = (2 * peak - entry - exit) / accel + Math.max(0, length - ramps) / peak;
    }
    seconds[kind] += time * repeat;
    distances[kind] += length * repeat;
  }
}

export function estimateMotion(timing, feed, settings = defaults, startXY = [0, 0]) {
  if (settings?.passes) {
    if (!validSchedule(settings) || !timing?.strokes?.length) return null;
    const { passes, acceleration, junction, spinUp } = settings;
    const reports = passes.map((row, index) => estimateMotion(timing, row.feed,
      { ...row, acceleration, junction, levels: 1, spinUp: index ? 0 : spinUp },
      index ? timing.strokes.at(-1)?.xy : startXY));
    if (reports.some(r => !r)) return null;
    for (let i = 1; i < passes.length; i++) {
      const length = Math.abs(passes[i].clearance - passes[i - 1].clearance);
      if (!length) continue;
      const report = reports[i];
      priceMoves([{ length, dx: 1, dy: 0, speed: passes[i].rapidZ / 60, kind: 'rapidZ' }],
        settings, report.seconds, report.distances);
      report.total = Math.round(Object.values(report.seconds).reduce((a,b) => a+b, 0));
    }
    const sum = name => Object.fromEntries(Object.keys(reports[0][name]).map(key =>
      [key, reports.reduce((s, r) => s + r[name][key], 0)]));
    const seconds = sum('seconds');
    return { passes: reports, seconds, distances: sum('distances'),
      total: Math.round(Object.values(seconds).reduce((a, b) => a + b, 0)),
      entries: reports.reduce((s, r) => s + r.entries, 0) };
  }
  if (!Number.isFinite(feed) || feed < 1 || feed > 300 || !Array.isArray(timing?.strokes)
      || !timing.strokes.length || !settings
      || Object.entries(choices).some(([key, options]) => key === 'depth'
        ? !Number.isFinite(settings.depth) || settings.depth < .001 || settings.depth > .3
        : !options.includes(settings[key]))) return null;
  const { levels, depth, clearance, approach, plunge, rapidZ, travel, spinUp } = settings;
  const distances = { straight: 0, corners: 0, travel: 0, plunge: 0, rapidZ: 0 };
  const seconds = { ...distances, spinUp };
  const strokes = timing.strokes;
  const count = strokes.length;
  let previous = null;
  function transfer(start, end, repeat) {
    const x = (end[0] - start.at(-2)) / unit, y = (end[1] - start.at(-1)) / unit;
    const length = Math.hypot(x, y);
    if (length) priceMoves([{ length, dx: x/length, dy: y/length, kind: 'travel', speed: travel/60 }],
      settings, seconds, distances, repeat);
  }
  for (const stroke of strokes) {
    const moves = stroke && cuttingMoves(stroke, feed, settings);
    if (!moves) return null;
    priceMoves(moves, settings, seconds, distances, levels);
    if (previous) transfer(previous, stroke.xy, levels);
    previous = stroke.xy;
  }
  // Offline simulation has no live probe position. Use the job datum once.
  transfer(startXY, strokes[0].xy, 1);
  if (levels > 1) transfer(previous, strokes[0].xy, levels - 1);
  const from = approach && approachChoices(settings).includes(approach) ? approach : clearance;
  const vertical = (length, rate, kind) => ({ length, dx: 1, dy: 0, speed: rate / 60, kind });
  for (let level = 1; level <= levels; level++) {
    const z = depth * level / levels;
    const down = [];
    if (clearance > from) down.push(vertical(clearance - from, rapidZ, 'rapidZ'));
    down.push(vertical(from + z, plunge, 'plunge'));
    priceMoves(down, settings, seconds, distances, count);
    priceMoves([vertical(clearance + z, rapidZ, 'rapidZ')], settings, seconds, distances, count);
  }
  const total = Object.values(seconds).reduce((sum, n) => sum + n, 0);
  return Number.isFinite(total) ? { total: Math.round(total), seconds, distances, entries: count * levels } : null;
}
