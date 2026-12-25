const assert = require('node:assert/strict');

(async () => {
  const {estimateRightAngle,profileBraking} = await import('../ui/src/pass-motion.js');
  const near = (actual, expected) => assert.ok(Math.abs(actual - expected) < .000001);
  const row = {feed: 100, acceleration: 10, junction_deviation: .010};
  const normal = estimateRightAngle(row);
  near(normal.speed, 35.058763);
  near(normal.brakingDistance, .121818);
  assert.deepEqual(normal.referenceAxes, []);
  assert.equal(normal.referenceJunction, null);

  const sharp = estimateRightAngle({...row, junction_deviation: .001});
  near(sharp.speed, 11.086554);
  near(sharp.brakingDistance, .137182);

  const slow = estimateRightAngle({...row, feed: 20});
  near(slow.speed, 20);
  assert.equal(slow.brakingDistance, 0);

  const inherited = estimateRightAngle({feed: 100}, ['$120=5.000', '$121=10.000', '$11=0.005']);
  near(inherited.speed, 17.529382);
  near(inherited.brakingDistance, .269242);
  assert.equal(inherited.referenceAcceleration, null);
  assert.equal(inherited.referenceJunction, null);

  const reference = estimateRightAngle({feed: 100}, ['$121=10.000']);
  assert.deepEqual(reference.referenceAxes, ['X']);
  assert.equal(reference.referenceAcceleration, 10);
  assert.equal(reference.referenceJunction, .010);
  near(reference.speed, normal.speed);

  const stop = estimateRightAngle({feed: 100, acceleration: 10}, ['$11=0.000']);
  assert.equal(stop.speed, 0);
  near(stop.brakingDistance, .138889);
  assert.equal(stop.referenceJunction, null);
  assert.equal(estimateRightAngle({feed: ''}), null);

  const passes=[{feed:100,acceleration:1},{feed:'20'}];
  const motion={acceleration:10,junction_deviation:.010};
  assert.deepEqual(profileBraking(passes,motion),[normal,slow]);
  assert.deepEqual(profileBraking(passes,{...motion,junction_deviation:.001})[0],sharp);
  assert.deepEqual(profileBraking(passes,{acceleration:'',junction_deviation:''},
    ['$120=5.000','$121=10.000','$11=0.005'])[0],inherited);
  assert.deepEqual(profileBraking(passes,{...motion,acceleration:null}),[]);
  assert.deepEqual(profileBraking([{feed:''},...passes],motion),[null,normal,slow]);
})().catch(error => { console.error(error); process.exitCode = 1; });
