// Manual setting choices and command construction, no serial or physical machine access.
const assert = require('node:assert/strict');
(async () => {
  const {jogSteps,jogAllowed,jogCommand,jogFeedOptions,spindleOptions} = await import('../ui/src/jog.js');
  assert.deepEqual(jogSteps,[.1,1,10,20]);
  const limits = {X:300,Y:180,Z:10};
  for (const value of ['custom',null,2.5,25]) assert.equal(jogAllowed(value,'X',limits),false);
  for (const sign of [-1,1]) {
    for (const axis of ['X','Y']) {
      assert.deepEqual(jogCommand(axis,sign,20,limits,75),
        {action:'jog',axis,distance:sign*20,feed:75});
    }
    assert.equal(jogCommand('Z',sign,20,limits,75),null);
    assert.equal(jogCommand('Z',sign,10,limits,75).distance,sign*10);
  }
  for (const {value:feed} of jogFeedOptions('300')) {
    for (const axis of ['X','Y','Z']) for (const sign of [-1,1]) {
      assert.deepEqual(jogCommand(axis,sign,.1,limits,String(feed)),
        {action:'jog',axis,distance:sign*.1,feed});
    }
  }
  assert.equal(jogCommand('Z',1,25,limits,100),null);
  for(const feed of [0,301,undefined,'bad']) assert.equal(jogCommand('X',1,1,limits,feed),null);
  assert.equal(jogFeedOptions('62.5').find(o=>o.value===62.5).label,'62,5 mm/min');
  const speeds=spindleOptions('345');
  assert.equal(speeds.find(o=>o.value===345).label,'34,5% · S345');
  assert.equal(speeds.at(-1).label,'100% · S1000');
  assert.ok(speeds.every(o=>Number.isInteger(o.value)&&o.value>=1&&o.value<=1000));
  console.log('Manual feed, directions, spindle values and limits passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
