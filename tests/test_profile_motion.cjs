const assert=require('node:assert/strict');

(async()=>{
  const {firstPass,changeTravel,changeSpinUp,travelOptions,toolPresets,passTravel,plunges}=
    await import('../ui/src/profile-motion.js');
  const first=firstPass();
  const next={...first,depth:.15,travel:changeTravel(first.travel,'isolation_rapid_z','100')};
  assert.equal(first.travel.isolation_rapid_z,300);
  assert.equal(next.travel.isolation_rapid_z,100);
  assert.equal(next.travel.plunge,20);
  assert.equal(first.stop_before,undefined);
  const controlled=changeTravel(next.travel,'isolation_approach_mm','.1');
  assert.equal(controlled.isolation_approach_mm,.1);
  assert.equal(changeTravel(controlled,'plunge','100').isolation_approach_mm,0);
  assert.equal(changeTravel({...controlled,plunge:25},'isolation_rapid_z','25').isolation_approach_mm,0);
  assert.equal(changeTravel({...controlled,isolation_approach_mm:1},'travel_clearance_mm','1').isolation_approach_mm,0);
  const choices=(key,values)=>travelOptions(key,values,'mm').map(opt=>Number(opt.value));
  assert.deepEqual(choices('isolation_approach_mm',{...controlled,plunge:100}),[0]);
  assert.ok(choices('isolation_approach_mm',{...controlled,travel_clearance_mm:.5}).every(n=>n<.5));
  assert.ok(!choices('isolation_rapid_z',controlled).includes(0));
  assert.deepEqual(choices('plunge',controlled),plunges);
  assert.deepEqual(toolPresets.drillFeed,toolPresets.millPlunge);
  assert.ok(toolPresets.stepDownMm.includes(.19));
  const legacy={depth:.05,feed:30,power:300,stop_before:true};
  const rows=changeSpinUp([legacy,first,next],'1.5');
  assert.deepEqual(rows[0],legacy);
  assert.equal(rows[1].travel.spin_up,1.5);
  assert.equal(rows[2].travel.spin_up,1.5);
  assert.equal(rows[2].travel.isolation_rapid_z,100);
  assert.equal(first.travel.spin_up,2);
  assert.equal(passTravel('37',0).plunge,37);
  assert.equal(passTravel('37',0).spin_up,0);
})().catch(error=>{console.error(error);process.exitCode=1;});
