export function projectGrid(cnc,workspace) {
  const grid=cnc.project_grid,datum=cnc.project_datum;
  if(!grid?.id||!workspace||!datum||grid.datumId!==datum.id||grid.setupId!==datum.setupId||
      grid.setupId!==workspace.setupId||grid.packageId!==workspace.packageId||
      grid.thicknessMm!==Number(workspace.thicknessMm)||grid.columns!==workspace.columns||
      grid.rows!==workspace.rows)return null;
  return grid;
}

// One source for disabled buttons and the reasons shown beside them.
export function projectReadiness({cnc={},known,pending,active,busy,xyReady,bounds,
  thickness,profile,profileError,capability,done,blocked,geometryError,
  reviewRequired,reviewAccepted,previewMatches,previewError,stageId,referenceDistance,referenceFeed,
  toolReference,baseGrid,mountingRequired}) {
  const base=[];
  const add=(list,id,text)=>list.push({id,text});
  if(!known)add(base,'connection','Brak aktualnego połączenia z panelem. Poczekaj na odczyt.');
  else if(cnc.preview)add(base,'offline','W lokalnym podglądzie pomiar i sterowanie CNC są wyłączone.');
  else if(!cnc.connected)add(base,'connection','Połącz CNC przyciskiem w górnym pasku.');
  else if(!cnc.fresh)add(base,'connection','Brak świeżego odczytu CNC — poczekaj na aktualny stan i pozycję.');
  else {
    if(active)add(base,'machine','Trwa program lub pomiar. Poczekaj na zakończenie albo użyj Stop.');
    else if(cnc.state!=='Idle')add(base,'machine',`CNC nie jest bezczynne: ${cnc.state||'stan nieznany'}. Sprawdź sterownik przed kolejną próbą.`);
    if(!Array.isArray(cnc.position)||cnc.position.length!==3||!cnc.position.every(Number.isFinite))add(base,'position','Brak kompletnych współrzędnych X/Y/Z. Poczekaj na odczyt.');
    if(cnc.probe_triggered===true)add(base,'probe-contact','Sonda nadal wykrywa styk. Odsuń frez lub rozewrzyj obwód przed szukaniem powierzchni.');
    else if(cnc.probe_triggered!==false)add(base,'probe-reading','Brak odczytu wejścia sondy. Poczekaj na aktualny odczyt.');
  }
  if(cnc.transport==='wifi'&&cnc.project_history_error)add(base,'history',cnc.project_history_error);
  if(pending)add(base,'pending','Trwa potwierdzanie poprzedniego polecenia.');
  if(cnc.probe_settings?.error)add(base,'probe-settings','Zapisz poprawne ustawienia sondowania przed pomiarem.');
  if(busy)add(base,'busy','Trwa przygotowanie projektu lub zapis X/Y.');
  const mechanical=stageId==='drilling'||stageId==='outline';
  if(mechanical&&(!baseGrid||!xyReady))add(base,'grid','Wykonaj mapę Z w etapie „Ścieżki”.');
  if(!mechanical&&!xyReady&&!cnc.preview)add(base,'xy','Ustaw frez w narożniku płytki i wybierz „Ustaw zero X/Y”.');
  if(!bounds)add(base,'bounds','Brak obszaru pomiaru PCB. Poczekaj na podgląd lub przygotuj go ponownie.');
  if(!Number.isFinite(Number(referenceDistance))||Number(referenceDistance)<.1||Number(referenceDistance)>10)add(base,'distance','Niepoprawny maksymalny zjazd pierwszego pomiaru Z.');
  if(!Number.isFinite(Number(referenceFeed))||Number(referenceFeed)<10||Number(referenceFeed)>60)add(base,'feed','Prędkość sondowania musi wynosić 10–60 mm/min.');
  if(toolReference&&(!mechanical||baseGrid)&&Array.isArray(cnc.position)&&cnc.position.slice(0,2).some((value,index)=>Math.abs(value-toolReference[index])>.01))
    add(base,'tool-reference','W zakładce Ruch ustaw narzędzie nad punktem odniesienia X −1 mm, Y −1 mm.');
  if(String(thickness).trim()===''||!Number.isFinite(Number(thickness))||Number(thickness)<.3||Number(thickness)>3)add(base,'stock','Podaj grubość laminatu od 0,3 do 3 mm.');
  const execute=[...base];
  if(!profile)add(execute,'tool','Wybierz przygotowany profil narzędzia dla tego etapu.');
  if(profileError)add(execute,'profile',profileError);
  else if(mountingRequired)add(execute,'mounting','Potwierdź mocowanie do cięcia na wylot.');
  if(!capability?.available)add(execute,'capability',capability?.reason||'Brak danych potrzebnych do wykonania tego etapu.');
  if(done)add(execute,'done','Ten etap został już wykonany. Wybierz kolejny etap lub nową płytkę.');
  if(blocked)add(execute,'geometry',geometryError||'Przejazdy nie przeszły sprawdzenia geometrii. Przygotuj podgląd i sprawdź wskazane miejsca.');
  if(reviewRequired&&!previewMatches)add(execute,previewError?'preview-retry':'preview',
    previewError?'Nie udało się odczytać podglądu zwężenia padów. Wczytaj podgląd ponownie.':'Trwa wczytywanie podglądu zwężenia padów. Poczekaj na czerwone obszary.');
  else if(reviewRequired&&!reviewAccepted)add(execute,'consent','Sprawdź czerwone obszary i zaznacz akceptację zwężenia padów i ścieżek.');
  return {measure:base,execute};
}

export function sdStartReadiness(cnc,pending) {
  if(!cnc.connected||cnc.transport!=='wifi')return [{id:'sd-reconnecting',text:'Poczekaj na połączenie ze sterownikiem przez Wi-Fi.'}];
  if(!cnc.fresh)return [{id:'connection',text:'Poczekaj na aktualny stan CNC.'}];
  if(pending)return [{id:'pending',text:'Trwa potwierdzanie poprzedniego polecenia.'}];
  if(cnc.state!=='Idle')return [{id:'machine',text:`Sterownik musi zgłosić bezczynność. Bieżący stan: ${cnc.state||'nieznany'}.`}];
  return [];
}

const instructions={
  xy:['Ustaw zero X/Y','xy'],
  stock:['Podaj grubość PCB','stock'],
  tool:['Wybierz profil narzędzia','tool'],
  profile:['Sprawdź profil narzędzia','tool'],
  'sd-outline':['Wybierz profil bez obrysu V','tool'],
  'sd-wifi':['Połącz przez Wi-Fi','connect'],
  consent:['Sprawdź i zaakceptuj pady','pads'],
  mounting:['Potwierdź mocowanie','mounting'],
  geometry:['Sprawdź geometrię','geometry'],
  'preview-retry':['Wczytaj podgląd ponownie','geometry'],
  'probe-contact':['Sprawdź styk sondy','probe'],
  'tool-reference':['Ustaw narzędzie w punkcie odniesienia','tool-reference'],
  'probe-settings':['Sprawdź ustawienia sondowania','settings'],
  distance:['Sprawdź ustawienia sondowania','settings'],
  feed:['Sprawdź ustawienia sondowania','settings'],
  capability:['Sprawdź dane projektu','geometry'],
  history:['Sprawdź zapis postępu'],
};

// Keep one visible step when two conditions refer to the same control.
export function projectReadinessItems(reasons,measurement,{cnc,known,active,sourceError,sdStart=false}) {
  const steps=new Map();
  for(const {id,text} of reasons){
    let instruction=instructions[id];
    if(id==='connection'&&!cnc.preview&&known&&!cnc.connected&&!sdStart)instruction=['Połącz CNC','connect'];
    if(id==='machine'&&!active&&cnc.state!=='Idle')instruction=['Sprawdź stan CNC','machine'];
    if(id==='bounds'&&sourceError)instruction=['Sprawdź podgląd płytki','geometry'];
    if(id==='sd-wifi'&&(!known||!cnc.connected)&&!steps.has('connect'))continue;
    const [label,target]=instruction||[];
    const key=target||id;
    if(!steps.has(key))steps.set(key,{key,label,target,reasons:[],blocksMeasurement:false});
    const step=steps.get(key);
    if(instruction===instructions['sd-wifi'])step.label=label;
    const reason=id==='bounds'&&sourceError?`Nie udało się odczytać podglądu PCB. ${sourceError}`:text;
    if(!step.reasons.includes(reason))step.reasons.push(reason);
    if(measurement.some(reason=>reason.id===id))step.blocksMeasurement=true;
  }
  return [...steps.values()].sort((a,b)=>Number(!!b.label)-Number(!!a.label));
}

export function firstProbePlan(cnc,distance,feed) {
  if(!Array.isArray(cnc.position)||cnc.position.length!==3||!cnc.position.every(Number.isFinite))return null;
  const travel=Number(distance);
  return {phase:'reference',start:[...cnc.position],targetZ:cnc.position[2]-travel,
    distanceMm:travel,feedMmMin:Number(feed)};
}

export function projectProbeFailure(cnc,setupId) {
  const cycle=cnc.project_cycle,probe=cnc.z_probe;
  if(cycle?.setupId!==setupId||cycle?.phase!=='failed'||!/(ALARM:5|PROBE_NO_CONTACT)/.test(String(probe?.error||cycle.error)))return null;
  // Older servers did not retain travel; only their fixed surface reference
  // can be reconstructed, not an arbitrary manual/drilling probe distance.
  const legacy=probe?.kind==='surface'&&probe.completed===0&&Array.isArray(cycle.position)
    ?firstProbePlan({position:cycle.position},1.4,20):null;
  return {error:probe?.error||cycle.error,code:String(probe?.error||cycle.error).includes('PROBE_NO_CONTACT')?'NO_CONTACT':'ALARM:5',attempt:probe?.attempt||legacy,
    reference:(probe?.attempt||legacy)?.phase==='reference'};
}
