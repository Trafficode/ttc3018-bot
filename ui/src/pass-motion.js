const referenceAcceleration = 10;
const referenceJunction = .010;
const halfAngleCosine = Math.SQRT1_2;

// Each pass supplies only its straight feed. An empty profile setting
// inherits the controller value, while null means conflicting legacy values.
export function profileBraking(passes, motion, info) {
  const {acceleration,junction_deviation}=motion;
  if(acceleration===null||junction_deviation===null)return [];
  return passes.map(({feed})=>estimateRightAngle({
    feed, acceleration:acceleration||undefined, junction_deviation:junction_deviation||undefined,
  },info));
}

export function estimateRightAngle({feed, acceleration, junction_deviation}, info = []) {
  const approach = Number(feed) / 60;
  if (!Number.isFinite(approach) || approach <= 0) return null;

  const settings = {};
  for (const line of info) {
    const match = /^\$(11|120|121)=([0-9]+(?:\.[0-9]+)?)$/.exec(line);
    if (match) settings[match[1]] = Number(match[2]);
  }
  const useReferenceX = !acceleration && !(settings[120] > 0);
  const useReferenceY = !acceleration && !(settings[121] > 0);
  const useReferenceJunction = junction_deviation == null && settings[11] === undefined;
  const accelerationX = acceleration || (useReferenceX ? referenceAcceleration : settings[120]);
  const accelerationY = acceleration || (useReferenceY ? referenceAcceleration : settings[121]);
  const junction = junction_deviation ?? settings[11] ?? referenceJunction;

  // The junction velocity changes in the diagonal direction for an X-to-Y turn.
  const junctionAcceleration = Math.SQRT2 * Math.min(accelerationX, accelerationY);
  const limit = Math.sqrt(junctionAcceleration * junction * halfAngleCosine / (1 - halfAngleCosine));
  const atCorner = Math.min(approach, limit);
  return {
    speed: atCorner * 60,
    brakingDistance: (approach ** 2 - atCorner ** 2) / (2 * accelerationX),
    referenceAxes: [useReferenceX && 'X', useReferenceY && 'Y'].filter(Boolean),
    referenceAcceleration: useReferenceX || useReferenceY ? referenceAcceleration : null,
    referenceJunction: useReferenceJunction ? referenceJunction : null,
  };
}
