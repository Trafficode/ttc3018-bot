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
  const attempted = signal(false);
  const pending = signal(null);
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
  const active = computed(() => activeStates.includes(job.value.state) || probing.value || cnc.value.project_cycle?.active === true);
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
  let lease = null;
  let probeLease = null;
  let cycleLease = null;
  let projectCycleLease = null;
  const acknowledgedProjectFailure = signal(null);
  let running = false;
  let pollTimer;
  let heartbeatTimer;
  let messageTimer;
  let refreshing = null;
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
    if (offline.value) return {tone: attempted.value ? 'error' : 'info', text: attempted.value ? 'Brak odpowiedzi panelu. Stan CNC nieznany — sprawdź maszynę.' : 'Łączenie z panelem stanowiska…'};
    if (cnc.value.connected && !cnc.value.fresh) return {tone: 'error', text: 'Brak aktualnego odczytu CNC. Sprawdź maszynę; sterowanie jest zablokowane.'};
    if (cnc.value.state === 'Alarm') return {tone: 'error', text: cnc.value.z_probe?.error ? probeFailureText(cnc.value.z_probe.error) : 'Sterownik zgłasza alarm. Sprawdź maszynę i wrzeciono.'};
    const failure=cnc.value.project_cycle;
    const probeRecovered=failure?.phase==='failed'&&/\bA?LARM:5\b/.test(failure.error||'')&&cnc.value.connected&&cnc.value.fresh&&cnc.value.state==='Idle'&&cnc.value.probe_tested===true;
    if (cnc.value.project_cycle?.active && cnc.value.project_cycle.phase==='preparing') return {tone:'info',text:cnc.value.project_cycle.measureOnly?'Przygotowanie pomiaru Z bez obróbki.':'Przygotowanie przejazdów. Zwężenie padów wymaga akceptacji podglądu przed ruchem.'};
    if (failure?.phase==='failed' && failure.error && failure.id!==acknowledgedProjectFailure.value && !probeRecovered) {
      const reconnected=cnc.value.connected&&cnc.value.fresh&&cnc.value.state==='Idle';
      return {tone:reconnected?'warning':'error',text:`Poprzednia próba: ${probeFailureText(failure.error)}${reconnected&&!cnc.value.probe_tested?' Teraz powtórz test STYK → BRAK STYKU.':''}`,dismissible:true};
    }
    if (probing.value) return {tone: 'warning', text: ['surface', 'calibration', 'profile_test'].includes(cnc.value.z_probe.kind) ? `Pomiar powierzchni: ${cnc.value.z_probe.completed} / ${cnc.value.z_probe.total} punktów. Pozostań przy stanowisku.` : 'Automatyczne zero Z: sondowanie aktywne. Pozostań przy stanowisku.'};
    if (job.value.state === 'failed') return {tone: 'error', text: job.value.error || 'Błąd programu. Sprawdź maszynę; nie ponawiaj poleceń w ciemno.'};
    if (actionError.value&&!probeRecovered) return {tone: 'error', text: probeFailureText(actionError.value), dismissible: true};
    if (profileError.value) return {tone:'error', text:profileError.value, dismissible:true};
    if (job.value.state === 'stopped' && acknowledgedStop.value !== stopEpoch.value) return {tone: 'warning', text: 'Program przerwany. Sprawdź wrzeciono, połączenie i zero materiału.', dismissible: true};
    if (connectionLost && !cnc.value.connected) {
      if (lastTransport==='wifi') return {tone:'error',text:tcp.value?.retrying?
        'Utracono TCP. Panel ponawia połączenie. Sprawdź maszynę i wrzeciono.':
        'Utracono połączenie Wi-Fi z CNC. Sprawdź maszynę i wrzeciono przed ponownym połączeniem.'};
      const status = usb.value;
      const recovery = status?.available ? ' USB jest dostępne. Połącz CNC ponownie i ustaw zero.' :
        status?.checks_remaining ? ' Sprawdzam, czy sterownik wrócił do USB.' :
        status?.available === false ? ' Sterownik jest niedostępny w USB.' : '';
      return {tone: 'error', text: 'Utracono połączenie CNC. Sprawdź maszynę i wrzeciono.' + recovery};
    }
    if (pending.value) return {tone: 'info', text: 'Oczekiwanie na potwierdzenie polecenia przez sterownik…'};
    if (job.value.parked_pass) return {tone:'info',text:'Wrzeciono wyłączone. Frezarka czeka na uruchomienie przejazdu.'};
    if (active.value) return {tone: job.value.state === 'paused' ? 'warning' : 'info', text: job.value.state === 'paused' ? 'Program wstrzymany. Wrzeciono może nadal pracować.' : 'Program aktywny. Pozostań przy stanowisku.'};
    if (latest.value) return {tone: 'success', text: latest.value};
    return {tone: cnc.value.connected ? 'success' : 'info', text: cnc.value.connected ? 'CNC połączone. Ruch wymaga Twojego polecenia.' : 'CNC rozłączone. Połącz sterownik przy stanowisku.'};
  });

  async function refresh(force = false) {
    if (refreshing) { await refreshing; if (!force) return; }
    refreshing = (async () => {
      try {
        const response = await fetcher('/api/status', {cache: 'no-store', signal: AbortSignal.timeout(5000)});
        if (!response.ok) throw new Error('Brak odpowiedzi');
        const next = await response.json();
        const oldJob = job.value;
        const oldProbe = cnc.value.z_probe?.state;
        const oldService = cnc.value.calibration?.job?.state;
        if (next.cnc.job?.state === 'stopped' && (oldJob.state !== 'stopped' || oldJob.id !== next.cnc.job.id)) stopEpoch.value++;
        connectionLost = next.cnc.connected ? false : (connectionLost || (wasConnected && !intentionalDisconnect));
        if (next.cnc.connected) lastTransport = next.cnc.transport;
        wasConnected = next.cnc.connected;
        if (intentionalDisconnect && !next.cnc.connected) connectionLost = false;
        intentionalDisconnect = false;
        if (next.cnc_usb && next.cnc_usb.epoch !== usbBaseline?.epoch) usbBaseline = next.cnc_usb;
        if (next.cnc.tcp_recovery && next.cnc.tcp_recovery.epoch !== tcpBaseline?.epoch) tcpBaseline = next.cnc.tcp_recovery;
        data.value = next;
        offline.value = false;
        if (!next.cnc.z_probe?.active) probeLease = null;
        if (!next.cnc.calibration?.cycle?.active) cycleLease = null;
        if (!next.cnc.project_cycle?.active && !next.cnc.project_recovery?.autoPending) projectCycleLease = null;
        if (next.cnc.z_probe?.state === 'completed' && oldProbe && oldProbe !== 'completed' && next.cnc.connected && (next.cnc.z_probe.kind !== 'surface' || next.cnc.surface_map?.valid)) info(next.cnc.project_cycle?.active&&!next.cnc.project_cycle.measureOnly ? 'Pomiar Z zakończony. Cykl przechodzi do obróbki etapu.' : next.cnc.project_cycle?.measureOnly ? 'Pomiar Z zakończony bez obróbki.' : ['surface', 'calibration', 'profile_test'].includes(next.cnc.z_probe.kind) ? next.cnc.calibration?.cycle?.active ? 'Pomiar Z zakończony. Cykl przechodzi do frezowania wzoru.' : 'Mapa Z gotowa. Sprawdź przewody przed startem.' : 'Zero Z ustawione sondą. Frez odsunięty 1 mm. Sprawdź prześwit przewodu przy wrzecionie.');
        if (next.cnc.calibration?.job?.state === 'completed' && activeStates.includes(oldService)) info(next.cnc.calibration.mode==='profile_test' ? 'Test zakończony. Zmierz pasek i rowek, a wyniki wpisz w etapie Kalibracja.' : 'Próba zakończona. Oceń miedź; kolejna iteracja użyje świeżego pola.');
        if (next.cnc.calibration?.job?.state === 'failed' && oldService !== 'failed') error(next.cnc.calibration.job.error || 'Próba przerwana. Sprawdź maszynę.');
        if (['failed', 'stopped'].includes(next.cnc.z_probe?.state) && oldProbe !== next.cnc.z_probe.state) error(probeFailureText(next.cnc.z_probe.error || 'Sondowanie przerwane. Sprawdź maszynę i zero.'));
        if (!activeStates.includes(next.cnc.job?.state) && !activeStates.includes(next.cnc.calibration?.job?.state)) lease = null;
        if (next.cnc.job?.state === 'completed' && activeStates.includes(oldJob.state)) info('Program zakończony. Sterownik zgłasza bezczynność.');
        const condition = [next.cnc.state === 'Alarm' ? 'Alarm CNC' : '', next.cnc.job?.error || ''].filter(Boolean).join(' · ');
        if (condition && condition !== lastCondition) record(condition);
        lastCondition = condition;
      } catch { offline.value = true; }
      finally { attempted.value = true; }
    })();
    try { await refreshing; } finally { refreshing = null; }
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
      const response = await fetcher('/api/cnc/action', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-PiloMill-Token': data.value.control_token}, body: JSON.stringify(payload), signal: AbortSignal.timeout(15000)});
      const result = await readApiJson(response, true);
      if (profileMutation) profileError.value = '';
      if (settingsMutation) {probeSettingsError.value = ''; info('Zapisano ustawienia sondowania.');}
      if (result.lease) lease = result.lease;
      if (result.probe_lease) probeLease = result.probe_lease;
      if (result.cycle_lease) cycleLease = result.cycle_lease;
      if (result.project_cycle_lease) projectCycleLease = result.project_cycle_lease;
      intentionalDisconnect = ['disconnect', 'job_stop'].includes(action);
      const messages = {connect: 'CNC połączone.', disconnect: 'CNC rozłączone przez operatora.', zero_xy: 'Zero X/Y ustawione.', zero_z: 'Zero Z ustawione.', job_load: 'Plik sprawdzony. Start wymaga potwierdzenia.', job_clear: 'Plik usunięty.', job_start: 'Uruchomienie programu zlecone.', job_pause: 'Pauza zlecona.', job_resume: 'Wznowienie zlecone.', job_stop: 'Przerwanie programu zlecone.', spindle_on: 'Polecenie włączenia wrzeciona przyjęte.', spindle_off: 'Polecenie wyłączenia wrzeciona przyjęte.'};
      if (messages[action]) info(messages[action]);
      if (action === 'service_save') info('Zapisano profil zagłębienia z zakończonej próby.');
      if (action === 'profile_create' || action === 'profile_update') {
        createdProfile.value = {id:result.id, name:result.name || payload.name};
        info(payload.source==='clear_calibration'?'Kalibracja wyczyszczona. Profil używa geometrii frezu.':
          payload.source==='settings'?`Zapisano ustawienia „${result.name || payload.name}”.`:
          `Zapisano profil „${result.name || payload.name}”.${action==='profile_update' ? ' Pliki CAM wymagają ponownego przygotowania.' : ' Wybierz go z listy, aby go użyć.'}`);
      }
      if (action === 'profile_select') info('Zmieniono wybrany profil. Poprzednia mapa Z straciła ważność.');
      if (action === 'profile_delete') info('Profil usunięty.');
      return true;
    } catch (cause) {
      if (profileMutation) {profileError.value = cause.message;record(cause.message);}
      else if (settingsMutation) {probeSettingsError.value = cause.message;record(cause.message);}
      else error(`${cause.message}. Sprawdź maszynę; nie ponawiaj polecenia w ciemno.`);
      return false;
    }
    finally { requests.delete(requestId); pending.value = [...requests.values()].at(-1) || null; await refresh(profileMutation||settingsMutation); }
  }

  // Only explicit UI confirmation calls this. Polling and mounting never execute actions.
  function snapshot() { return JSON.stringify([cnc.value.connected, cnc.value.position, job.value.id, cnc.value.surface_map?.id, cnc.value.surface_map?.valid, cnc.value.calibration?.session, cnc.value.calibration?.map?.id, cnc.value.calibration?.map?.valid, cnc.value.calibration?.repeat?.id, cnc.value.calibration?.repeat?.valid, cnc.value.calibration_profiles?.selected?.fingerprint, cnc.value.probe_settings?.revision]); }
  async function confirmedSend(payload, before, valid, execute) {
    await refresh(true);
    if (!known.value || pending.value || snapshot() !== before || !valid()) {
      error('Stan CNC, pozycja lub plik zmieniły się. Polecenie nie zostało wysłane.'); return false;
    }
    if (execute) {
      actionError.value='';
      pending.value = payload.action;
      try { const result=await execute(); if(result?.project_cycle_lease)projectCycleLease=result.project_cycle_lease; return true; }
      catch (cause) { error(cause.message); return false; }
      finally { pending.value = null; await refresh(true); }
    }
    return send(payload);
  }
  async function heartbeat() {
    if (projectCycleLease && (cnc.value.project_cycle?.active || cnc.value.project_recovery?.autoPending) && data.value?.control_token) {
      try { await fetcher('/api/cnc/action',{method:'POST',headers:{'Content-Type':'application/json','X-PiloMill-Token':data.value.control_token},body:JSON.stringify({action:'project_cycle_heartbeat',lease:projectCycleLease}),signal:AbortSignal.timeout(2000)}); } catch { /* Only the operator lease can continue a stage. */ }
    }
    if (cycleLease && cnc.value.calibration?.cycle?.active && data.value?.control_token) {
      try { await fetcher('/api/cnc/action', {method:'POST',headers:{'Content-Type':'application/json','X-PiloMill-Token':data.value.control_token},body:JSON.stringify({action:'profile_test_heartbeat',lease:cycleLease}),signal:AbortSignal.timeout(2000)}); } catch { /* The owner expires the cycle; no observer may continue it. */ }
    }
    if (probeLease && probing.value && data.value?.control_token) {
      try { await fetcher('/api/cnc/action', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-PiloMill-Token': data.value.control_token}, body: JSON.stringify({action: 'probe_heartbeat', lease: probeLease}), signal: AbortSignal.timeout(2000)}); } catch { /* The RPi aborts a probe if its owning browser disappears. */ }
    }
    if (lease && active.value && data.value?.control_token) {
      try { await fetcher('/api/cnc/action', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-PiloMill-Token': data.value.control_token}, body: JSON.stringify({action: 'job_heartbeat', lease}), signal: AbortSignal.timeout(2000)}); } catch { /* RPi expires the lease and requests hold. */ }
    }
    if (running) heartbeatTimer = clock.setTimeout(heartbeat, 2000);
  }
  async function poll() { await refresh(); if (running) pollTimer = clock.setTimeout(poll, known.value && cnc.value.connected ? 500 : 3000); }
  function start() { if (running) return; running = true; poll(); heartbeat(); }
  function stop() { running = false; clock.clearTimeout(pollTimer); clock.clearTimeout(heartbeatTimer); clock.clearTimeout(messageTimer); }
  function acknowledge() {
    if(cnc.value.project_cycle?.phase==='failed'&&cnc.value.project_cycle.id!==acknowledgedProjectFailure.value){acknowledgedProjectFailure.value=cnc.value.project_cycle.id;actionError.value='';latest.value='';return;}
    if (actionError.value) actionError.value = '';
    else if (profileError.value) profileError.value = '';
    else if (job.value.state === 'stopped') {acknowledgedStop.value = stopEpoch.value; latest.value = '';}
  }
  return {data, cnc, job, active, probing, known, manualReady, connectReady, usb, tcp, pending, offline, notice, events, createdProfile, profileError, probeSettingsError, refresh, send, snapshot, confirmedSend, info, error, start, stop, acknowledge};
}
