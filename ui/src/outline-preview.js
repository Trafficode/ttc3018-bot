// Schema 3 records tool centres in Gerber mm. Match the milling-side datum
// used by cam_geometry.transform_geometry, including mirrored back copper.
export function outlineSlots(machining,side,source){
  const {version,boundsMm,slots}=machining||{};
  if(!source?.bounds||version!==3||!['F.Cu','B.Cu'].includes(side)||!Array.isArray(slots)||
     !Array.isArray(boundsMm)||boundsMm.length!==4||!boundsMm.every(Number.isFinite))return [];
  // The manifest bounds include the Edge.Cuts stroke. Use its centre,
  // never its outside edge, to align with the nominal CAM outline.
  const [x0,y0,x1,y1]=boundsMm,[left,bottom,right,top]=source.bounds;
  const cx=(x0+x1)/2,cy=(y0+y1)/2,sign=side==='B.Cu'?-1:1;
  return slots.filter(slot=>Number.isFinite(slot?.diameterMm)&&slot.diameterMm>0&&
    Array.isArray(slot.slotEnds)&&slot.slotEnds.length===2&&slot.slotEnds.every(p=>
      Array.isArray(p)&&p.length===2&&p.every(Number.isFinite)))
    .map(({slotEnds,diameterMm})=>({diameterMm,
      slotEnds:slotEnds.map(([x,y])=>[(left+right)/2+sign*(x-cx),(bottom+top)/2+y-cy])}));
}

export function stagePreview(stage,visual,source,slots){
  if(stage!=='outline'||!visual)return visual;
  return {...visual,holes:source?.mountingHoles||[],slots};
}
