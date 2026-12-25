const assert=require('node:assert/strict');
(async()=>{
 const {probeBlockReason,probeIndicator}=await import('../ui/src/probe-ready.js');
 const state={known:true,pending:null,active:false,distance:10,feed:20,cnc:{connected:true,fresh:true,state:'Idle',probe_tested:true,probe_triggered:false,position:[0,0,1]}};
 assert.equal(probeBlockReason(state),'');
 const contact={...state.cnc,probe_triggered:true};
 assert.deepEqual(probeIndicator(contact,true),{state:'contact',label:'Styk'});
 assert.deepEqual(probeIndicator(state.cnc,true),{state:'open',label:'Brak styku'});
 for(const patch of [{connected:false},{fresh:false},{probe_triggered:null},{probe_triggered:undefined},{probe_triggered:0}]){
   assert.deepEqual(probeIndicator({...contact,...patch},true),{state:'unavailable',label:'Brak odczytu'});
 }
 assert.equal(probeIndicator(contact,false).state,'unavailable');
 assert.match(probeBlockReason({...state,cnc:{...state.cnc,probe_triggered:true}}),/Rozewrzyj/);
 assert.equal(probeBlockReason({...state,cnc:{...state.cnc,probe_tested:false}}),'');
 assert.match(probeBlockReason({...state,distance:10.1}),/0,1 do 10/);
 assert.match(probeBlockReason({...state,cnc:{...state.cnc,state:'Jog'}}),/musi stać/);
 assert.match(probeBlockReason({...state,cnc:{...state.cnc,position:null}}),/współrzędnych/);
 console.log('Probe readiness: contact/release, exact blocking reason, 10 mm, Idle and coordinates PASS');
})().catch(e=>{console.error(e);process.exitCode=1;});
