const assert = require('node:assert/strict');

(async () => {
  const {outlineSlots,stagePreview} = await import('../ui/src/outline-preview.js');
  const cad = {
    version:3, boundsMm:[49.925,-73.075,98.075,-44.925],
    slots:[-53.15,-64.85].map(y=>({diameterMm:1,slotEnds:[[51.65,y],[53.15,y]]}))
  };
  const source = {bounds:[0,0,48,28],holes:[{point:[8,5],diameterMm:1}],mountingHoles:[]};
  const front=outlineSlots(cad,'F.Cu',source);
  const back=outlineSlots(cad,'B.Cu',source);
  const rounded=slots=>slots.map(s=>s.slotEnds.flat().map(n=>Number(n.toFixed(5))));
  assert.deepEqual(rounded(front),[[1.65,19.85,3.15,19.85],[1.65,8.15,3.15,8.15]]);
  assert.deepEqual(rounded(back),[[46.35,19.85,44.85,19.85],[46.35,8.15,44.85,8.15]]);
  assert.deepEqual(outlineSlots({...cad,version:2},'F.Cu',source),[]);
  assert.deepEqual(outlineSlots({...cad,slots:[null,{}]},'F.Cu',source),[]);
  assert.deepEqual(outlineSlots(cad,'F.Cu',null),[]);
  assert.equal(stagePreview('drilling',source,source,front),source);
  assert.equal(stagePreview('isolation',source,source,front),source);
  const layout=stagePreview('outline',source,source,front);
  assert.deepEqual(layout.holes,[]);
  assert.equal(layout.slots.length,2);
  assert.equal(layout.slots[0].diameterMm,1);
  const prepared={paths:[[[1,2],[3,4]]]};
  source.mountingHoles=[{point:[10.5,4.5],diameterMm:3.4}];
  assert.deepEqual(stagePreview('outline',prepared,source,front),{
    ...prepared,holes:source.mountingHoles,slots:front
  });
})().catch(error=>{console.error(error);process.exitCode=1;});
