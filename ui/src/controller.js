import {signal, computed} from '@preact/signals';
import {readApiJson} from './api-json.js';

export function probeFailureText(message) {
  const raw=String(message||'');
  if(raw.includes('PROBE_NO_CONTACT'))return 'Nie wykryto styku w dopuszczalnym zjeździe. Ustaw frez ponownie nad miedzią i ponów etap. Nie ustawiono zera Z i nie uruchomiono obróbki.';
  if(!/\bA?LARM:5\b/.test(raw))return raw;
  return 'ALARM:5 — sonda nie wykryła styku z miedzią w zadanym zakresie zjazdu. Sprawdź położenie frezu nad miedzią, odległość od powierzchni i obwód sondy.';
}

export const activeStates = ['running', 'draining', 'pausing', 'paused', 'resuming'];
export function createController(fetcher = fetch, clock = globalThis) {
  const data = signal(null);
  const offline = signal(true);
  const statusRead = signal('');
  const attempted = signal(false);
  const pending = signal(null);
  const manualDraft = signal(null);
  const actionError = signal('');
  const latest = signal('');
  const createdProfile = signal(null);
  const profileError = signal('');
  const probeSettingsError = signal('');
  const events = signal([]);
  const stopEpoch = signal(0);
  const acknowledgedStop = signal(-1);
  const cnc = computed(() => data.value?.cnc || {});
  const job = computed(() => activeStates.includes(cnc.value.calibration?.job?.state) ? cnc.value.calibration.job : (cnc.value.job || {state: 'empty'}));
  const probing = computed(() => cnc.value.z_probe?.active === true);
  const active = computed(() => activeStates.includes(job.value.state) || probing.value || cnc.value.project_cycle?.active === true || cnc.value.calibration?.cycle?.active === true);
  const known = computed(() => !!data.value && !offline.value);
  const manualReady = computed(() => known.value && cnc.value.connected && cnc.value.fresh && cnc.value.state === 'Idle' && !active.value && !pending.value);
  const connectReady = computed(() => known.value && !active.value && !pending.value && (!cnc.value.connected || (cnc.value.fresh && cnc.value.state === 'Idle')));
  let usbBaseline = null;
  let tcpBaseline = null;
  const usb = computed(() => {
    const current = data.value?.cnc_usb;
    if (!current || !usbBaseline || !known.value) return null;
    return {...current, disconnects: current.disconnects - usbBaseline.disconnects,
      returns: current.returns - usbBaseline.returns};
  });
  const tcp = computed(() => {
    const current = cnc.value.tcp_recovery;
    if (!current || !tcpBaseline || !known.value) return null;
    return {...current, disconnects: current.disconnects-tcpBaseline.disconnects,
      returns: current.returns-tcpBaseline.returns, resumes: current.resumes-tcpBaseline.resumes};
  });
  const acknowledgedProjectFailure = signal(null);
  let running = false;
  let pollTimer;
  let messageTimer;
  let refreshing = null;
  let networkEpoch = 0;
  let failedReads = 0;
  let lastReadAt = 0;
  let lastCondition = '';
  let wasConnected = false;
  let lastTransport = null;
  let intentionalDisconnect = false;
  let connectionLost = false;
  const requests = new Map();
  const record = text => { events.value = [{text, time: new Date().toLocaleTimeString('pl-PL')}, ...events.value].slice(0, 20); };
  const info = text => {
    record(text); latest.value = text;
    clock.clearTimeout(messageTimer);
    messageTimer = clock.setTimeout(() => { latest.value = ''; }, 6000);
  };
  const error = text => { actionError.value = text; record(text); };
  const notice = computed(() => {
    if (offline.value && statusRead.value === 'checking') return {tone:'info',text:'Sprawdzanie stanu stanowiska…'};
    if (offline.value && statusRead.value === 'delayed') return {tone:'warning',text:'Odczyt z RPi opóźniony. Oczekiwanie na aktualny stan.'};
    if (offline.value) return {tone: attempted.value ? 'error' : 'info', text: attempted.value ? 'Brak łączności z RPi. Stan CNC nieznany. Sprawdź stanowisko.' : 'Łączenie z panelem stanowiska…'};
    if (cnc.value.connected && !cnc.value.fresh && cnc.value.awaiting_status) return {tone:'warning',text:'Oczekiwanie na pozycję z frezarki. Kolejny ruch będzie dostępny po odczycie.'};
    if (cnc.value.connected && !cnc.value.fresh) return {tone: 'error', text: 'Brak aktualnego odczytu CNC. Sprawdź maszynę; sterowanie jest zablokowane.'};
    if (cnc.value.state === 'Alarm') return {tone: 'error', text: cnc.value.z_probe?.error ? probeFailureText(cnc.value.z_probe.error) : 'Sterownik zgłasza alarm. Sprawdź maszynę i wrzeciono.'};
    const failure=cnc.value.project_cycle;
    const sd=cnc.value.project_sd;
    if(sd?.active){
      if(sd.phase==='reconnecting')return {tone:cnc.value.connected?'info':'warning',
        text:cnc.value.connected?'RPi sprawdza pozycję i pomiar Z przed startem SD.':
          sd.retryEnabled?'RPi ponawia Wi-Fi przed startem pliku z karty.':'Ponawianie Wi-Fi jest wstrzymane.'};
      if(actionError.value)return {tone:'error',text:actionError.value,dismissible:true};
      if(sd.phase==='stop_unconfirmed')return {tone:'error',text:sd.error||'Zatrzymanie niepotwierdzone. Sprawdź frezarkę przy maszynie.'};
      if(sd.phase==='running'&&sd.finishSignalAt!=null&&!cnc.value.connected)
        return {tone:'warning',text:'Zapisano sygnał końca pliku SD. RPi sprawdzi pozycję po odzyskaniu Wi-Fi.'};
      if(!cnc.value.connected)return {tone:'warning',text:sd.retryEnabled
        ?'RPi ponawia połączenie. Sterownik może nadal wykonywać plik z karty SD.'
        :'Brak połączenia. Sterownik może nadal wykonywać plik z karty SD.'};
      if(sd.error)return {tone:'warning',text:sd.error};
      return {tone:'info',text:'Etap z karty SD. Stan i polecenia są w Projekcie.'};
    }
    const probeRecovered=failure?.phase==='failed'&&/\bA?LARM:5\b/.test(failure.error||'')&&cnc.value.connected&&cnc.value.fresh&&cnc.value.state==='Idle'&&cnc.value.probe_triggered===false;
    if (cnc.value.project_cycle?.active && cnc.value.project_cycle.phase==='preparing') return {tone:'info',text:cnc.value.project_cycle.measureOnly?'Przygotowanie pomiaru Z bez obróbki.':'Przygotowanie przejazdów. Zwężenie padów wymaga akceptacji podglądu przed ruchem.'};
    if (cnc.value.project_history_error) return {tone:'error',text:cnc.value.project_history_error};
    if (cnc.value.project_recovery) {
      if (actionError.value) return {tone:'error',text:actionError.value,dismissible:true};
      return {tone:'warning',text:`Przerwano etap PCB. Zapisano ${cnc.value.project_recovery.finished} z ${cnc.value.project_recovery.total} przejazdów. W zakładce Projekt możesz wznowić etap lub usunąć zapis.`};
    }
    if (failure?.phase==='failed' && failure.error && failure.id!==acknowledgedProjectFailure.value && !probeRecovered) {
      const reconnected=cnc.value.connected&&cnc.value.fresh&&cnc.value.state==='Idle';
      return {tone:reconnected?'warning':'error',text:`Poprzednia próba: ${probeFailureText(failure.error)}`,dismissible:true};
    }
    if (probing.value) return {tone: 'warning', text: ['surface', 'calibration', 'profile_test'].includes(cnc.value.z_probe.kind) ? `Pomiar powierzchni: ${cnc.value.z_probe.completed} / ${cnc.value.z_probe.total} punktów. Pozostań przy stanowisku.` : 'Automatyczne zero Z: sondowanie aktywne. Pozostań przy stanowisku.'};
    if (job.value.state === 'failed') return {tone: 'error', text: job.value.error || 'Błąd programu. Sprawdź maszynę; nie ponawiaj poleceń w ciemno.'};
    if (actionError.value&&!probeRecovered) return {tone: 'error', text: probeFailureText(actionError.value), dismissible: true};
    if (profileError.value) return {tone:'error', text:profileError.value, dismissible:true};
    if (job.value.state === 'stopped' && acknowledgedStop.value !== stopEpoch.value) return {tone: 'warning', text: 'Program przerwany. Sprawdź wrzeciono, połączenie i zero materiału.', dismissible: true};
    if (!cnc.value.connected && (connectionLost || cnc.value.tcp_recovery?.retrying)) {
      if (lastTransport==='wifi' || cnc.value.tcp_recovery?.retrying) return {tone:'error',text:cnc.value.tcp_recovery?.retrying?
        'Utracono TCP. Panel ponawia połączenie. Sprawdź maszynę i wrzeciono.':
        'Utracono połączenie Wi-Fi z CNC. Sprawdź maszynę i wrzeciono przed ponownym połączeniem.'};
      const status = usb.value;
      const recovery = status?.available ? ' USB jest dostępne. Połącz CNC ponownie i ustaw zero.' :
        status?.checks_remaining ? ' Sprawdzam, czy sterownik wrócił do USB.' :
        status?.available === false ? ' Sterownik jest niedostępny w USB.' : '';
      return {tone: 'error', text: 'Utracono połączenie CNC. Sprawdź maszynę i wrzeciono.' + recovery};
    }
    if (cnc.value.connected && cnc.value.fresh && cnc.value.state === 'Jog') return {tone:'info',text:'Trwa ruch ręczny.'};
    if (pending.value === 'jog') return {tone:'info',text:'Wysłano polecenie ruchu. Oczekiwanie na sterownik…'};
    if (pending.value) return {tone: 'info', text: 'Oczekiwanie na potwierdzenie polecenia przez sterownik…'};
    if (job.value.parked_pass) return {tone:'info',text:'Wrzeciono wyłączone. Frezarka czeka na uruchomienie przejazdu.'};
    if (active.value) return {tone: job.value.state === 'paused' ? 'warning' : 'info', text: job.value.state === 'paused' ? 'Program wstrzymany. Wrzeciono może nadal pracować.' : 'RPi wykonuje program. Możesz zamknąć panel. Pozostań przy stanowisku.'};
    if (latest.value) return {tone: 'success', text: latest.value};
    if (failure?.phase === 'completed') return {tone:'success',text:'Etap PCB zakończony. Możesz przygotować kolejny etap.'};
    if (job.value.state === 'completed') return {tone:'success',text:'Program zakończony.'};
    if(cnc.value.preview)return {tone:'info',text:'Sterowanie CNC jest wyłączone. Zmiany zapisują się tylko w tym podglądzie.'};
    return {tone: cnc.value.connected ? 'success' : 'info', text: cnc.value.connected ? 'CNC połączone. Ruch wymaga Twojego polecenia.' : 'CNC rozłączone. Połącz sterownik przy stanowisku.'};
  });

  function invalidateStatus(reason) {
    networkEpoch++;
    statusRead.value=reason;
    failedReads=reason==='offline'?2:0;
    offline.value=true;
  }

  async function refresh(force = false) {
    while (refreshing) { await refreshing; if (!force) return; }
    const epoch=networkEpoch;
    const read = (async () => {
      try {
        const response = await fetcher('/api/status', {cache: 'no-store', signal: AbortSignal.timeout(5000)});
        if (!response.ok) throw new Error('Brak odpowiedzi');
        const next = await response.json();
        if (epoch!==networkEpoch) return;
        const oldJob = job.value;
        const oldProbe = cnc.value.z_probe?.state;
        const oldService = cnc.value.calibration?.job?.state;
        const oldSd = cnc.value.project_sd;
        if (next.cnc.job?.state === 'stopped' && (oldJob.state !== 'stopped' || oldJob.id !== next.cnc.job.id)) stopEpoch.value++;
        connectionLost = next.cnc.connected ? false : (connectionLost || (wasConnected && !intentionalDisconnect));
        if (next.cnc.connected) lastTransport = next.cnc.transport;
        wasConnected = next.cnc.connected;
        if (intentionalDisconnect && !next.cnc.connected) connectionLost = false;
        intentionalDisconnect = false;
        if (next.cnc_usb && next.cnc_usb.epoch !== usbBaseline?.epoch) usbBaseline = next.cnc_usb;
        if (next.cnc.tcp_recovery && next.cnc.tcp_recovery.epoch !== tcpBaseline?.epoch) tcpBaseline = next.cnc.tcp_recovery;
        data.value = next;
        failedReads=0;
        lastReadAt=Date.now();
        statusRead.value='';
        offline.value = false;
        if (oldSd?.phase==='reconnecting'&&next.cnc.project_sd?.id===oldSd.id&&
            ['ready','waiting'].includes(next.cnc.project_sd.phase)) actionError.value='';
        if (next.cnc.z_probe?.state === 'completed' && oldProbe && oldProbe !== 'completed' && next.cnc.connected && (next.cnc.z_probe.kind !== 'surface' || next.cnc.surface_map?.valid)) info(next.cnc.project_cycle?.active&&!next.cnc.project_cycle.measureOnly ? next.cnc.project_cycle.delivery==='sd'?'Pomiar Z zakończony. Start pliku z SD wymaga potwierdzenia.':'Pomiar Z zakończony. Cykl przechodzi do obróbki etapu.' : next.cnc.project_cycle?.measureOnly ? 'Pomiar Z zakończony bez obróbki.' : ['surface', 'calibration', 'profile_test'].includes(next.cnc.z_probe.kind) ? next.cnc.calibration?.cycle?.active ? 'Pomiar Z zakończony. Cykl przechodzi do frezowania wzoru.' : 'Mapa Z gotowa. Sprawdź przewody przed startem.' : 'Zero Z ustawione sondą. Frez odsunięty 1 mm. Sprawdź prześwit przewodu przy wrzecionie.');
        if (next.cnc.calibration?.job?.state === 'completed' && activeStates.includes(oldService)) info(next.cnc.calibration.mode==='profile_test' ? 'Test zakończony. Zmierz pasek i rowek, a wyniki wpisz w etapie Kalibracja.' : 'Próba zakończona. Oceń miedź; kolejna iteracja użyje świeżego pola.');
        if (next.cnc.calibration?.job?.state === 'failed' && oldService !== 'failed') error(next.cnc.calibration.job.error || 'Próba przerwana. Sprawdź maszynę.');
        if (['failed', 'stopped'].includes(next.cnc.z_probe?.state) && oldProbe !== next.cnc.z_probe.state) error(probeFailureText(next.cnc.z_probe.error || 'Sondowanie przerwane. Sprawdź maszynę i zero.'));
        if (next.cnc.job?.state === 'completed' && activeStates.includes(oldJob.state)) info('Program zakończony. Sterownik zgłasza bezczynność.');
        const condition = [next.cnc.state === 'Alarm' ? 'Alarm CNC' : '', next.cnc.job?.error || ''].filter(Boolean).join(' · ');
        if (condition && condition !== lastCondition) record(condition);
        lastCondition = condition;
      } catch {
        if (epoch!==networkEpoch) return;
        failedReads++;
        statusRead.value=data.value && !active.value && cnc.value.state!=='Alarm' && failedReads===1 && Date.now()-lastReadAt<8000?'delayed':'offline';
        offline.value=true;
      }
      finally { attempted.value = true; }
    })();
    refreshing=read;
    try { await read; } finally { if(refreshing===read)refreshing=null; }
  }

  async function send(payload, urgent = false) {
    if (['job_stop','probe_stop'].includes(payload.action) && cnc.value.project_cycle?.active) payload={action:'project_cycle_stop'};
    if ((!urgent && pending.value) || !known.value || !data.value?.control_token) return false;
    const action = payload.action;
    const profileMutation = ['profile_create','profile_update','profile_select','profile_delete'].includes(action);
    const settingsMutation = action === 'probe_settings_save';
    const requestId = Symbol(action);
    requests.set(requestId, action);
    pending.value = action;
    try {
      const response = await fetcher('/api/cnc/action', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-PiloMill-Token': data.value.control_token}, body: JSON.stringify({...payload,command_revision:cnc.value.command_revision}), signal: AbortSignal.timeout(15000)});
      const result = await readApiJson(response, true);
      if (profileMutation) profileError.value = '';
      if (settingsMutation) {probeSettingsError.value = ''; info('Zapisano ustawienia sondowania.');}
      intentionalDisconnect = ['disconnect', 'job_stop'].includes(action);
      const messages = {connect: 'CNC połączone.', disconnect: 'CNC rozłączone przez operatora.', zero_xy: 'Zero X/Y ustawione.', zero_z: 'Zero Z ustawione.', job_load: 'Plik sprawdzony. Start wymaga potwierdzenia.', job_clear: 'Plik usunięty.', job_start: 'Uruchomienie programu zlecone.', job_pause: 'Pauza zlecona.', job_resume: 'Wznowienie zlecone.', job_stop: 'Przerwanie programu zlecone.', spindle_on: 'Polecenie włączenia wrzeciona przyjęte.', spindle_off: 'Polecenie wyłączenia wrzeciona przyjęte.'};
      if(action==='project_recovery_discard'){
        actionError.value='';acknowledgedProjectFailure.value=cnc.value.project_cycle?.id;
        info('Usunięto zapis wznowienia.');
      }
      if (messages[action]) info(messages[action]);
      if (action === 'service_save') info('Zapisano profil zagłębienia z zakończonej próby.');
      if (action === 'profile_create' || action === 'profile_update') {
        createdProfile.value = {id:result.id, name:result.name || payload.name};
        info(payload.source==='clear_calibration'?'Kalibracja wyczyszczona. Profil używa geometrii frezu.':
          payload.source==='settings'?`Zapisano ustawienia „${result.name || payload.name}”.`:
          `Zapisano profil „${result.name || payload.name}”.${action==='profile_update' ? ' Pliki CAM wymagają ponownego przygotowania.' : ' Wybierz go z listy, aby go użyć.'}`);
      }
      if (action === 'profile_select') info(cnc.value.preview?'Wybrano profil w lokalnym podglądzie.':'Zmieniono wybrany profil. Poprzednia mapa Z straciła ważność.');
      if (action === 'profile_delete') info('Profil usunięty.');
      return true;
    } catch (cause) {
      if (profileMutation) {profileError.value = cause.message;record(cause.message);}
      else if (settingsMutation) {probeSettingsError.value = cause.message;record(cause.message);}
      else error(`${cause.message}. Sprawdź maszynę; nie ponawiaj polecenia w ciemno.`);
      return false;
    }
    finally { requests.delete(requestId); pending.value = [...requests.values()].at(-1) || null; await refresh(true); }
  }

  async function saveManual(manual,revision) {
    if (!known.value || pending.value) return;
    manualDraft.value=manual;
    pending.value='panel_settings';
    try {
      const response=await fetcher('/api/pcb-projects/session',{method:'POST',
        headers:{'Content-Type':'application/json','X-PiloMill-Token':data.value.control_token},
        body:JSON.stringify({revision,changes:{manual}}),signal:AbortSignal.timeout(5000)});
      await readApiJson(response,true);
    } catch (cause) { error(cause.message); }
    finally { await refresh(true); manualDraft.value=null; if(pending.value==='panel_settings')pending.value=null; }
  }

  // Only explicit UI confirmation calls this. Polling and mounting never execute actions.
  function snapshot(action) {
    // Movement changes position while the operator is reading the dialog.
    // Only the confirmed interrupt is scoped to the cycle instead of XYZ.
    if(action==='project_interrupt'){
      const cycle=cnc.value.project_cycle;
      return JSON.stringify([data.value?.panel_workspace?.setupId,cycle?.id,cycle?.active]);
    }
    return JSON.stringify([cnc.value.command_revision,data.value?.panel_workspace?.revision,cnc.value.project_cycle?.id,cnc.value.project_cycle?.phase,job.value.state,cnc.value.z_probe?.state,cnc.value.connected, cnc.value.position, job.value.id, cnc.value.surface_map?.id, cnc.value.surface_map?.valid, cnc.value.calibration?.session, cnc.value.calibration?.map?.id, cnc.value.calibration?.map?.valid, cnc.value.calibration?.repeat?.id, cnc.value.calibration?.repeat?.valid, cnc.value.calibration_profiles?.selected?.fingerprint, cnc.value.probe_settings?.revision]); }
  async function confirmedSend(payload, before, valid, execute) {
    await refresh(true);
    if (!known.value || pending.value || snapshot(payload.action) !== before || !valid()) {
      error('Stan CNC, pozycja lub plik zmieniły się. Polecenie nie zostało wysłane.'); return false;
    }
    if (execute) {
      actionError.value='';
      pending.value = payload.action;
      try { await execute(); return true; }
      catch (cause) { error(cause.message); return false; }
      finally { pending.value = null; await refresh(true); }
    }
    return send(payload);
  }
  async function poll() { await refresh(); if (running) pollTimer = clock.setTimeout(poll, (known.value && cnc.value.connected) || statusRead.value==='delayed' ? 500 : 3000); }
  function start() { if (running) return; running = true; poll(); }
  function stop() { running = false; clock.clearTimeout(pollTimer); clock.clearTimeout(messageTimer); }
  function acknowledge() {
    if(cnc.value.project_cycle?.phase==='failed'&&cnc.value.project_cycle.id!==acknowledgedProjectFailure.value){acknowledgedProjectFailure.value=cnc.value.project_cycle.id;actionError.value='';latest.value='';return;}
    if (actionError.value) actionError.value = '';
    else if (profileError.value) profileError.value = '';
    else if (job.value.state === 'stopped') {acknowledgedStop.value = stopEpoch.value; latest.value = '';}
  }
  return {data, cnc, job, active, probing, known, manualReady, manualDraft, connectReady, usb, tcp, pending, offline, statusRead, invalidateStatus, notice, events, createdProfile, profileError, probeSettingsError, refresh, send, saveManual, snapshot, confirmedSend, info, error, start, stop, acknowledge};
}
