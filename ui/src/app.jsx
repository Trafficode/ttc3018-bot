import {render} from 'preact';
import {useEffect, useLayoutEffect, useRef, useState} from 'preact/hooks';
import {IconX, IconArrowLeft, IconArrowsMaximize, IconArrowsMinimize, IconPlugConnected, IconPlugConnectedX, IconTemperature, IconDroplet, IconInfoCircle, IconAlertTriangle, IconChevronDown, IconChevronUp, IconArrowsMove, IconFocus2, IconFileCode, IconTool, IconPlayerPlay, IconPlayerPause, IconPlayerStop, IconFolder, IconSettings, IconCamera, IconPower, IconRefresh, IconRotateClockwise, IconWifi} from '@tabler/icons-preact';
import {createController} from './controller.js';
import {surfaceMatches, defaultSurfaceSettings} from './surface-plan.js';
import {FilePanel} from './FilePanel.jsx';
import {ProjectPanel} from './ProjectPanel.jsx';
import {projectActionLabel} from './project-setup.js';
import {ProbeSettingsPanel} from './ProbeSettingsPanel.jsx';
import './service.css';
import {JogPanel} from './JogPanel.jsx';
import {ProfileBar,formatPassSettings} from './Profiles.jsx';
import {ProfileHub,mobileProfiles} from './PcbProfiles.jsx';
import {Disclosure} from './FieldHelp.jsx';
import {ZeroPanel} from './ZeroPanel.jsx';
import {probeBlockReason} from './probe-ready.js';
import {ParameterField} from './ParameterField.jsx';
import {probeDistanceLimit,probeNumber,probeSettings} from './probe-settings.js';
import './style.css';
import './probe.css';
import './compact.css';
import './desktop.css';
import './project-compact.css';
import {attachAppLifecycle,reloadIfPanelUpdated} from './pwa.js';
import {attachPullToRefresh} from './pull-to-refresh.js';
import {InstallApp} from './InstallApp.jsx';
import {MobileDisclosure,MobileLayoutContext,MobilePages,MobileRow,MobileSheet,MobileStopContext,useMobileViewport,usePortraitPanel} from './MobileSheet.jsx';
import {ProfileNavigation} from './ProfileNavigation.jsx';
import './mobile.css';
import './profile-pages.css';

const controller = createController();
attachAppLifecycle(controller);
const tabs = [{id:'file',label:'Projekt',icon:IconFolder},{id:'move',label:'Ruch',icon:IconArrowsMove},{id:'profiles',label:'Profile',icon:IconSettings}];
const machineNames = {Idle: 'Bezczynne', Run: 'Praca', Jog: 'Ruch ręczny', Alarm: 'Alarm'};
const jobNames = {ready: 'Gotowy plik', running: 'Praca', draining: 'Kończenie ruchu', pausing: 'Zatrzymywanie', paused: 'Pauza', resuming: 'Wznawianie', completed: 'Zakończono', stopped: 'Przerwano', failed: 'Błąd'};

function Button({icon: Icon, children, ...props}) { return <button type="button" {...props}>{Icon && <Icon size={19} aria-hidden="true"/>}<span>{children}</span></button>; }
function Positions({cnc}) {
  return <section class="positions" aria-label="Pozycja względem zera materiału"><p>Pozycja (G54)</p><div class="axes">{['X','Y','Z'].map((axis,index) => <div key={axis}><strong>{axis}</strong><output id={`position-${axis}`}>{controller.known.value && cnc.connected && cnc.fresh && Number.isFinite(cnc.position?.[index]) ? cnc.position[index].toFixed(3) : '—'}</output><small>mm</small></div>)}</div></section>;
}
function Header({onRequest,cameraOpen,onCamera,settingsOpen,onSettings,preparing=false,mobile=false,back,profileCloseLabel,screenTitle}) {
  const cnc = controller.cnc.value;
  const status = controller.data.value;
  const notice = controller.notice.value;
  const [details, setDetails] = useState(false);
  const screenHeading=useRef(null);
  useLayoutEffect(()=>{screenHeading.current?.focus({preventScroll:true});},[screenTitle]);
  const link = cnc.transport === 'wifi' ? 'CNC Wi-Fi' : cnc.transport === 'usb' ? 'CNC USB' : 'CNC połączone';
  const waiting = controller.statusRead.value;
  const badge = !controller.known.value ? (waiting==='delayed'?'Opóźniony odczyt RPi':waiting==='checking'?'Sprawdzanie stanu':'Stan nieznany') : cnc.connected ? `${link} · ${cnc.fresh ? (machineNames[cnc.state] || cnc.state) : cnc.awaiting_status ? 'oczekuje na odczyt' : 'brak odczytu'}` : 'CNC rozłączone';
  const Icon = cnc.connected ? IconPlugConnected : IconPlugConnectedX;
  const job = controller.job.value;
  const canPause = controller.known.value && cnc.connected && cnc.fresh && !job.parked_pass &&
    ['running','draining','paused'].includes(job.state) && !controller.probing.value;
  const isPaused = job.state === 'paused';
  const environment = status?.environment;
  const probeContact = controller.known.value && cnc.connected && cnc.fresh ? cnc.probe_triggered : null;
  const probeLabel = probeContact === true ? 'STYK' : probeContact === false ? 'BRAK STYKU' : 'BRAK ODCZYTU';
  const usb = controller.known.value && status?.cnc_usb;
  const tcp = controller.known.value && cnc.tcp_recovery;
  const usbLabel = usb?.available == null ? 'USB: brak odczytu' : cnc.transport==='usb' ? 'USB' :
    usb.available ? 'USB dostępne' : usb.checks_remaining ? 'USB: sprawdzanie' : 'USB niedostępne';
  const badgeClass=`connection ${!controller.known.value || (cnc.connected && !cnc.fresh) ? 'unknown' : cnc.connected ? 'connected' : 'disconnected'}`;
  const compactBadge=!controller.known.value?(waiting==='checking'||waiting==='delayed'?'Oczekiwanie na RPi':'RPi · brak odczytu'):!cnc.connected?'Rozłączone':
    `${cnc.transport==='usb'?'USB':'Wi-Fi'} · ${cnc.fresh?(machineNames[cnc.state]||cnc.state):'Oczekiwanie'}`;
  const links=<>
      {usb && <span class="usb-status" title="Zdarzenia USB od uruchomienia usługi na RPi">{usbLabel} · Utraty {usb.disconnects} · Powroty {usb.returns}</span>}
      {tcp && <span id="tcp-status" class="usb-status" title="Zdarzenia TCP od uruchomienia usługi na RPi">
        TCP · Utraty {tcp.disconnects} · Połączenia {tcp.returns} · Wznowienia {tcp.resumes}
        {tcp.retrying&&<> · Próby {tcp.attempt}/{tcp.limit} <button type="button" class="text-button"
          onClick={()=>controller.send({action:'tcp_retry_cancel'},true)}>Anuluj</button></>}
      </span>}
  </>;
  const environmentReadout=<div class="environment" aria-label="Warunki otoczenia"><div><span>Temperatura</span><strong><IconTemperature size={21} aria-hidden="true"/>{!controller.offline.value && environment?.ok ? `${environment.temperature_c.toFixed(1)} °C` : '—'}</strong></div><div><span>Wilgotność</span><strong><IconDroplet size={21} aria-hidden="true"/>{!controller.offline.value && environment?.ok ? `${environment.humidity_percent.toFixed(1)} %` : '—'}</strong></div><div id="probe-indicator" class={`probe-indicator ${probeContact === true ? 'contact' : probeContact === false ? 'open' : 'unavailable'}`} role="status" aria-live="polite" aria-atomic="true" title="Stan logiczny wejścia PROBE raportowany przez sterownik. Zwarcie krokodylków powinno zmieniać wskazanie."><IconFocus2 size={22} aria-hidden="true"/><span>PROBE</span><strong>{probeLabel}</strong></div></div>;
  const stop=()=>controller.send({action:controller.probing.value?'probe_stop':'job_stop'},true);
  const togglePause=()=>isPaused?onRequest('job_resume'):controller.send({action:'job_pause',job_id:job.id},true);
  const stationDetails=<section id="station-details" class="station-details">
      {mobile&&<><p>{badge}</p><div class="connection-summary">{links}</div>{environmentReadout}</>}
      <p>Odczyt CNC: {cnc.fresh ? 'aktualny' : 'nieaktualny'} · Kamera: {status?.camera?.ok ? 'dostępna' : 'niedostępna'} · Czujnik: {environment?.ok ? `odczyt sprzed ${environment.age_seconds?.toFixed(1)} s` : 'brak odczytu'}</p>
      {cnc.usb_console&&<div class="usb-console"><strong>Diagnostyka USB · {cnc.usb_console.active?'rejestruje':'czeka na połączenie'}</strong>
        <p>{cnc.usb_console.error || (cnc.usb_console.last ? `${new Date(cnc.usb_console.last.time).toLocaleTimeString('pl-PL')} · ${cnc.usb_console.last.event}` : 'Komunikaty ESP32 zapisują się automatycznie po otwarciu portu USB.')}</p>
      </div>}{mobile&&canPause&&<Button icon={isPaused?IconPlayerPlay:IconPlayerPause} onClick={togglePause}>{isPaused?'Wznów':'Pauza'}</Button>}
      <InstallApp/><ol>{controller.events.value.length ? controller.events.value.map(event => <li><time>{event.time}</time>{event.text}</li>) : <li>Brak zdarzeń w tej sesji przeglądarki.</li>}</ol></section>;
  const report=notice.tone==='warning'||notice.tone==='error';
  const screenStatus=!controller.known.value?'Brak odczytu':!cnc.connected?'Rozłączone':!cnc.fresh?'Oczekiwanie':
    cnc.state==='Idle'?'Gotowa':(machineNames[cnc.state]||cnc.state);
  const ScreenIcon=cnc.transport==='wifi'?IconWifi:Icon;
  const backButton=profileCloseLabel?<button type="button" class="topbar-back" aria-label={profileCloseLabel} onClick={back}><IconX size={21}/></button>:back&&<Button class="topbar-back" icon={IconArrowLeft} onClick={back}>Wróć</Button>;
  return <header class={`topbar${controller.active.value?' station-active':''}${screenTitle?' profile-topbar':''}`}>
    {screenTitle?<>{backButton}<h1 ref={screenHeading} tabIndex={-1} class="profile-topbar-title" title={screenTitle}>{screenTitle}</h1>
      <button type="button" id="cnc-badge" class={`${badgeClass} profile-topbar-status`}
        data-ready={screenStatus==='Gotowa'} data-alarm={cnc.state==='Alarm'}
        aria-label={`Stan stanowiska: ${badge}`} aria-expanded={details} onClick={()=>setDetails(true)}>
        <ScreenIcon size={18} aria-hidden="true"/>{screenStatus}
      </button></>:<div class={`brand${back?' brand-with-back':''}`}>{backButton}<div><h1>Bark Beetle</h1>{!mobile&&<span>TTC3018</span>}</div><span class="connection-summary">
      {mobile?<button type="button" id="cnc-badge" class={`${badgeClass} mobile-station-status`}
        aria-label={`Stan stanowiska: ${badge}`} aria-expanded={details} onClick={()=>setDetails(true)}><Icon size={16} aria-hidden="true"/>{back?screenStatus:compactBadge}</button>
         :<><span id="cnc-badge" tabIndex={-1} class={badgeClass}><Icon size={20} aria-hidden="true"/>{badge}</span>{links}</>}
    </span></div>}
    {!mobile&&<><Positions cnc={cnc}/>{environmentReadout}</>}
    <div class="header-actions"><Button id="camera-toggle" class="top-icon" icon={IconCamera} aria-label="Kamera" title="Kamera" aria-expanded={cameraOpen} aria-controls="camera-aside" onClick={onCamera}/><Button id="tab-settings" class="top-icon" icon={IconSettings} aria-label="Ustawienia" title="Ustawienia" aria-pressed={settingsOpen} aria-controls={settingsOpen?'tool-settings':undefined} onClick={onSettings}/><Button id="connect-cnc" class="connect" icon={IconPlugConnected} title={cnc.connected ? 'Rozłącz CNC' : 'Połącz CNC'} aria-label={cnc.connected ? 'Rozłącz CNC' : 'Połącz CNC'} disabled={!controller.connectReady.value||preparing||!!status?.cam_preparing} onClick={() => onRequest(cnc.connected ? 'disconnect' : 'connect')}>{controller.pending.value === 'connect' ? 'Łączenie…' : controller.pending.value === 'disconnect' ? 'Rozłączanie…' : cnc.connected ? 'Rozłącz' : 'Połącz'}</Button>{!mobile&&canPause&&<Button id="top-job-pause" icon={isPaused ? IconPlayerPlay : IconPlayerPause}
        title={isPaused ? 'Wznów program' : 'Pauza nie wyłącza wrzeciona'}
        onClick={togglePause}>{isPaused?'Wznów':'Pauza'}</Button>}<Button id="top-job-stop" class="stop" icon={IconPlayerStop} disabled={!controller.known.value || !controller.active.value} title={controller.active.value ? 'Przerwij aktywne zadanie lub pomiar' : 'Brak aktywnego zadania do przerwania'} onClick={stop}>Stop</Button></div>
    {mobile?<>{report&&<button type="button" id="station-notice" class={`station-notice ${notice.tone}`} onClick={()=>setDetails(true)}>
      <IconInfoCircle size={18} aria-hidden="true"/><span role={notice.tone==='error'?'alert':'status'}>{notice.text}</span><IconChevronDown size={16} aria-hidden="true"/>
    </button>}<MobileSheet title="Stan stanowiska" open={details} onClose={()=>setDetails(false)}>
      <p class={`mobile-status-message ${notice.tone}`}>{notice.text}</p>
      {notice.dismissible&&<Button onClick={controller.acknowledge}>Rozumiem</Button>}
      {stationDetails}<p class="hint">W razie niebezpieczeństwa użyj fizycznego wyłącznika maszyny.</p>
    </MobileSheet></>:<>
      <section id="station-notice" class={`station-notice ${notice.tone}`} role={notice.tone === 'error' ? 'alert' : 'status'} aria-live={notice.tone === 'error' ? 'assertive' : 'polite'} aria-atomic="true"><IconInfoCircle size={23} aria-hidden="true"/><p>{notice.text}</p>{notice.dismissible && <button type="button" class="text-button" onClick={controller.acknowledge}>Rozumiem</button>}<button type="button" class="text-button details-toggle" aria-label="Szczegóły stanu stanowiska" aria-expanded={details} aria-controls="station-details" onClick={() => setDetails(!details)}>Szczegóły {details ? <IconChevronUp size={17}/> : <IconChevronDown size={17}/>}</button></section>
      {details&&stationDetails}
    </>}
  </header>;
}

function Confirmation({request, onClose, onConfirm, mobile, page=false}) {
  const ref = useRef();
  const [transport,setTransport] = useState('wifi');
  const [checked,setChecked] = useState({});
  const checks=Object.entries(request?.checks||{});
  const sheet=mobile||!!request?.bottomSheet;
  useLayoutEffect(() => {
    setTransport('wifi');
    setChecked({});
    const dialog=ref.current;
    if(!dialog||sheet)return;
    dialog.showModal();
    dialog.querySelector('#dialog-cancel').focus({preventScroll:true});
    return ()=>{if(dialog.open)dialog.close();};
  }, [request,sheet]);
  const paragraphs=text=>text.split(/\n+/).filter(Boolean).map((line,index)=><p key={index}>{line}</p>);
  const actions=request&&<div class="button-row"><Button id="dialog-cancel" onClick={onClose}>Anuluj</Button><Button id="dialog-confirm" class={request.bottomSheet?'primary profile-delete-confirm':'primary'} disabled={checks.some(([k])=>!checked[k])} onClick={()=>onConfirm(transport,checked)}>{request.label}</Button></div>;
  const fixedActions=sheet&&!!(request?.details||request?.bottomSheet||checks.length);
  const contents=request&&<>
      {!sheet&&<div class="dialog-heading"><IconAlertTriangle size={32} aria-hidden="true"/><div><small>Potwierdzenie operatora</small><h2 id="dialog-title">{request.title}</h2></div></div>}
      {sheet?<div id="dialog-description">{paragraphs(request.description)}</div>
        :<p id="dialog-description">{request.description}</p>}
      {checks.length>0&&<div class="park-checks">{checks.map(([key,label])=><label key={key} class="profile-confirm-measurement">
        <input type="checkbox" checked={!!checked[key]} onChange={e=>setChecked({...checked,[key]:e.currentTarget.checked})}/>{label}
      </label>)}</div>}
      {request.details&&<details class="project-action-details">
        <summary><IconInfoCircle size={18} aria-hidden="true"/>Parametry etapu</summary>
        <div>{paragraphs(request.details)}</div>
      </details>}
      {request.payload.action==='connect' ? <fieldset class="connection-options">
        <legend>Połączenie ze sterownikiem</legend>
        <label><input type="radio" name="cnc-transport" value="wifi" checked={transport==='wifi'} onChange={()=>setTransport('wifi')}/>
          <strong>Wi-Fi</strong><small>{controller.cnc.value.wifi_endpoint}</small></label>
        <label><input type="radio" name="cnc-transport" value="usb" checked={transport==='usb'} onChange={()=>setTransport('usb')}/>
          <strong>USB</strong></label>
        {!controller.cnc.value.usb_console?.active && (transport==='usb'||controller.data.value?.cnc_usb?.available) &&
          <p class="muted">Pierwsze otwarcie USB do diagnostyki może zresetować sterownik. Potwierdź, gdy frezarka i wrzeciono stoją.</p>}
      </fieldset> : !request.bottomSheet&&<p class="muted">{request.stationRuns ? 'Po potwierdzeniu RPi poprowadzi tę operację także po zamknięciu panelu.' : 'Polecenie zostanie wysłane dopiero po potwierdzeniu.'}</p>}
      {!fixedActions&&actions}
      {!sheet&&controller.active.value&&<Button class="stop" id="dialog-stop" icon={IconPlayerStop} onClick={() => {onClose(); controller.send({action: controller.probing.value ? 'probe_stop' : 'job_stop'}, true);}}>Przerwij program teraz</Button>}
    </>;
  if(page)return <MobilePages open pageKey={request?.payload.action} bodyClass="profile-confirmation"
    scrollable={request?.payload.source==='clear_calibration'}>{contents}</MobilePages>;
  return sheet?<MobileSheet id="action-dialog" title={request?.title} open={!!request}
    onClose={onClose} scrollable={fixedActions} footer={fixedActions?actions:undefined}>{contents}</MobileSheet>
    :<dialog ref={ref} id="action-dialog" aria-labelledby="dialog-title" aria-describedby="dialog-description" onCancel={event => {event.preventDefault(); onClose();}}>{contents}</dialog>;
}

function Camera() {
  const ok = !controller.offline.value && controller.data.value?.camera?.ok;
  const [collapsed, setCollapsed] = useState(false);
  const [paused, setPaused] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [failed, setFailed] = useState(false);
  useEffect(() => { if (ok) setFailed(false); }, [ok, controller.data.value]);
  return <section class={`camera-panel panel ${collapsed ? 'collapsed' : ''} ${expanded ? 'expanded' : ''}`} aria-labelledby="camera-heading"><div class="panel-heading"><h2 id="camera-heading">Podgląd na żywo</h2><div class="camera-actions"><Button aria-label={paused ? 'Wznów podgląd' : 'Wstrzymaj podgląd'} title={paused ? 'Wznów podgląd' : 'Wstrzymaj podgląd'} icon={paused ? IconPlayerPlay : IconPlayerPause} onClick={() => {setPaused(!paused); setFailed(false);}}/><Button class="expand-camera" aria-label={expanded ? 'Zmniejsz kamerę' : 'Powiększ kamerę'} title={expanded ? 'Przywróć mały podgląd' : 'Powiększ podgląd do co najmniej połowy ekranu'} aria-pressed={expanded} icon={expanded ? IconArrowsMinimize : IconArrowsMaximize} onClick={() => {setExpanded(!expanded);setCollapsed(false);}}/><Button class="collapse-camera" aria-label={collapsed ? 'Rozwiń kamerę' : 'Zwiń kamerę'} icon={collapsed ? IconChevronDown : IconChevronUp} onClick={() => {setCollapsed(!collapsed);setExpanded(false);}}/></div></div>{!collapsed && <><div class="camera-stage">{ok && !paused && !failed ? <img id="camera" src="/camera.mjpg" alt="Obraz z kamery stanowiska CNC" onError={() => setFailed(true)}/> : <p><IconCamera size={28}/>{paused ? 'Podgląd wstrzymany' : 'Kamera niedostępna'}</p>}</div><div class="camera-meta"><span>{ok && !paused && !failed ? '960 × 540 · 8 kl./s' : 'Podgląd stanowiska'}</span><a href="/camera.jpg" target="_blank" rel="noopener">Zdjęcie</a></div></>}</section>;
}

function App() {
  const mobile=usePortraitPanel();
  const shell=useRef(null);
  const toolScroll=useRef(null);
  const [pullHint,setPullHint]=useState('');
  const [projectRefresh,setProjectRefresh]=useState(0);
  useMobileViewport(shell,mobile);
  const [tab, setTab] = useState('file');
  const [profileKind,setProfileKind] = useState('isolation');
  const [profilePath,setProfilePath]=useState([]);
  const [profileDirty,setProfileDirty]=useState(false);
  useEffect(()=>{
    setPullHint('');
    if(!mobile||!shell.current)return;
    return attachPullToRefresh(shell.current,setPullHint,async()=>{
      if(!profileDirty&&await reloadIfPanelUpdated())return;
      await controller.refresh(true);
      if(controller.known.value)setProjectRefresh(value=>value+1);
    });
  },[mobile,profileDirty]);
  const [profileDiscard,setProfileDiscard]=useState(false);
  const [projectBrowsing,setProjectBrowsing]=useState(true);
  const [settingsOpened,setSettingsOpened]=useState(false);
  const [settingsProbe,setSettingsProbe]=useState(false);
  const [manualFile,setManualFile]=useState(false),[projectPreparing,setProjectPreparing]=useState(false);
  const [cameraOpen,setCameraOpen]=useState(false);
  const previousTool=useRef('file');
  const [jobPhase, setJobPhase] = useState('cut');
  const [fileFeed, setFileFeed] = useState('100');
  const [originalFeed, setOriginalFeed] = useState(true);
  const workspace=controller.data.value?.panel_workspace;
  const settings={...workspace?.manual,...controller.manualDraft.value};
  const step=settings?.step??.1, customStep=String(settings?.customStep??'');
  const feed=String(settings?.feed??300), power=String(settings?.power??300);
  const requestedProbeDistance=String(settings?.probeDistance??1);
  const saveManual=changes=>controller.saveManual(changes,workspace?.revision);
  const setStep=value=>saveManual({step:value});
  const setCustomStep=value=>saveManual({step:'custom',customStep:Number(value.trim().replace(',','.'))});
  const setPower=value=>saveManual({power:Number(value)});
  const setFeed=value=>saveManual({feed:Number(value)});
  const setProbeDistance=value=>saveManual({probeDistance:Number(value)});
  const [zeroReturn,setZeroReturn] = useState('file');
  const [request, setRequest] = useState(null);
  const [surfaceSettings, setSurfaceSettings] = useState(null);
  const [useSurfaceMap, setUseSurfaceMap] = useState(true);
  const [useServiceDepth, setUseServiceDepth] = useState(false);
  const inputRef = useRef();
  const opener = useRef();
  const cnc = controller.cnc.value;
  const limits = probeSettings(cnc);
  const probeFeed = limits.z_feed_mm_min;
  const travelText = `Przejazdy XY nad materiałem: ${limits.xy_feed_mm_min} mm/min · prześwit ${probeNumber(limits.travel_clearance_mm)} mm.`;
  const probeDistance = Number(requestedProbeDistance)>limits.max_descent_mm
    ? String(limits.max_descent_mm) : requestedProbeDistance;
  const job = controller.job.value;
  useEffect(()=>{
    if(cnc.project_cycle?.active||cnc.project_recovery)setManualFile(false);
    else if(!cnc.calibration?.cycle?.active&&cnc.job?.id&&!cnc.job.pcb_flow&&controller.active.value)setManualFile(true);
  },[cnc.project_cycle?.id,cnc.project_recovery?.id,cnc.job?.id,controller.active.value]);
  const manual = controller.manualReady.value;
  const free = controller.known.value && !controller.pending.value && !controller.active.value;
  const powerValid = Number.isInteger(Number(power)) && Number(power) >= 1 && Number(power) <= 1000;
  const bounds = job.bounds_mm;
  const fileFeedValid = Number.isFinite(Number(fileFeed)) && Number(fileFeed) >= 1 && Number(fileFeed) <= 300;
  const surfaceReady = cnc.surface_map?.valid && (job.pcb_flow?.projectSetupId ? cnc.surface_map.job_id===job.id : surfaceMatches(cnc.surface_map, job.id, surfaceSettings, bounds));
  const flowStartReady = !job.pcb_flow || (job.state==='ready' && (job.pcb_flow.zPreparation==='grid3' ? surfaceReady && useSurfaceMap && cnc.surface_map.columns>=3 && cnc.surface_map.rows>=3 && (job.pcb_flow.kind!=='outline' || cnc.surface_map.perimeterOnly) : cnc.z_probe?.kind==='point' && cnc.z_probe.state==='completed' && cnc.z_probe.job_id===job.id));
  const probeReason = probeBlockReason({cnc,known:controller.known.value,pending:controller.pending.value,active:controller.active.value,distance:probeDistance,feed:probeFeed});
  const probeReady = !probeReason;
  useEffect(() => {setSurfaceSettings(job.pcb_flow?.kind==='outline' ? {...defaultSurfaceSettings(job.bounds_mm),perimeterOnly:true} : null);setUseSurfaceMap(true);setUseServiceDepth(false);setOriginalFeed(true);setFileFeed(String(job.max_feed || 100));setJobPhase(job.pcb_flow ? 'prepare' : 'cut');}, [job.id]);
  useEffect(() => {if (cnc.z_probe?.active && cnc.z_probe.kind === 'surface') setJobPhase('prepare'); else if (cnc.z_probe?.state === 'completed' && cnc.z_probe.kind === 'surface') setJobPhase('cut');}, [cnc.z_probe?.active, cnc.z_probe?.state]);
  useEffect(() => {controller.start(); return controller.stop;}, []);
  useEffect(() => {setOriginalFeed(true);setUseServiceDepth(false);}, [cnc.calibration_profiles?.selected?.fingerprint]);
  function ask(action, extra = {}) {
    if (request) return;
    const startsProbe=['probe_start','surface_start','profile_test_start','profile_test_prepare','project_recovery_measure','service_prepare'].includes(action);
    const usesStationSettings=startsProbe||action==='job_start';
    if (usesStationSettings&&limits.error){controller.error('Zapisz poprawne ustawienia stanowiska przed uruchomieniem.');return;}
    if (action === 'job_start') {
      const profile = cnc.calibration_profiles?.selected;
      const matches = profile?.model ? job.cam_profile?.id === profile.id && job.cam_profile?.fingerprint === profile.fingerprint : !job.cam_profile;
      if (!matches) {controller.error('Plik NC nie odpowiada aktywnemu profilowi. Wygeneruj CAM na PC albo wybierz profil zgodny z plikiem.');return;}
    }
    if (action === 'job_start' && !originalFeed && !fileFeedValid) return;
    const id = job.id;
    const {execute, details, description, park, reuseMapId, ...parameters} = extra;
    const payload = {action, ...parameters};
    if(usesStationSettings&&limits.revision)
      payload.probe_settings_revision=limits.revision;
    const localLimit=probeDistanceLimit(cnc,1.4);
    const referenceDistance=probeDistanceLimit(cnc,Number(extra.distance));
    const canChangeBoard=()=>controller.connectReady.value&&!!controller.data.value?.panel_workspace?.setupId&&
      !controller.cnc.value.project_recovery&&!controller.data.value?.cam_preparing;
    const deletingProfile=action==='profile_delete'||action==='process_profile_delete';
    const definitions = {
      profile_test_finish: ['Powtórzyć przejazd wykańczający?', `Profil: ${cnc.calibration_profiles?.selected?.name}. Ta sama głębokość ${extra.depth} mm, ten sam tor i zapisana kompensacja Z. Bez dodatkowego pogłębiania.\n\nPotwierdzasz, że laminat, mocowanie, narzędzie i zero nie zostały zmienione. Usuń opiłki przy zatrzymanym wrzecionie i sprawdź przewód sondy na obudowie wrzeciona poza obszarem ruchu. Program ponownie uruchomi wrzeciono i wykona jeden przejazd. Pozostań przy fizycznym wyłączniku.`, 'Wykonaj jeden przejazd', () => controller.manualReady.value && controller.cnc.value.calibration?.repeat?.available && controller.cnc.value.calibration?.repeat?.id === extra.repeat_id],
      profile_delete: ['Usunąć profil?', `Profil „${extra.name}” zostanie usunięty z listy. Jeśli jest wybrany, aplikacja przełączy się na Domyślny. Pliki CAM przygotowane dla usuniętego profilu nie będą zgodne z nowym wyborem.`, 'Usuń profil', () => controller.known.value && !controller.active.value && (!controller.cnc.value.connected || controller.manualReady.value)],
      process_profile_delete: ['Usunąć profil?', `Profil „${extra.name}” zostanie usunięty.${extra.legacy?' Ten zestaw zniknie z listy wierteł i frezów do obrysu.':''} Etapy przygotowane z tym profilem wymagają ponownego przygotowania.`, 'Usuń profil', () => controller.known.value && !controller.active.value],
      profile_update: ['Wyczyścić kalibrację?', `Zapisane pomiary profilu „${extra.name}” przestaną wpływać na obliczenia. Ustawienia frezu i frezowania pozostaną zapisane. Przed użyciem profilu w projekcie PCB zapisz nową kalibrację i przelicz CAM.`, 'Wyczyść kalibrację', () => extra.source==='clear_calibration' && controller.known.value && !controller.active.value && (!controller.cnc.value.connected || controller.manualReady.value)],
      project_execute: [extra.delivery==='sd'?(reuseMapId?'Przygotować SD z mapą Z ze Ścieżek?':'Przygotować etap z karty SD?'):'Wykonać etap PCB?', description,
        projectActionLabel(extra.delivery,reuseMapId), () => {
          const next=controller.cnc.value;
          return controller.manualReady.value && next.probe_triggered===false &&
            (extra.delivery!=='sd'||next.transport==='wifi') &&
            (!reuseMapId||(next.surface_map?.valid && next.surface_map.id===reuseMapId &&
              next.surface_map.job_id===next.job?.id && next.job?.state==='completed'));
        }],
      project_measure: ['Zmierzyć powierzchnię Z?', description, 'Zmierz Z', () => controller.manualReady.value && controller.cnc.value.probe_triggered===false],
      project_restart: ['Zacząć projekt od nowa?', 'Utworzysz nową płytkę i wrócisz do etapu Ścieżki. Ustaw ponownie zero X/Y i zmierz Z. Historia poprzedniej płytki zostanie zachowana.', 'Zacznij od nowa', canChangeBoard],
      project_close: ['Zakończyć projekt?', 'Wrócisz do listy projektów. Przy ponownym otwarciu tego projektu zaczniesz nową płytkę. Historia dotychczasowej pracy zostanie zachowana.', 'Zakończ projekt', canChangeBoard],
      project_sd_mark_park: [park?.title,park?.description,park?.label,()=>park.valid(controller.cnc.value)],
      project_sd_restore_park: [park?.title,park?.description,park?.label,()=>park.valid(controller.cnc.value)],
      project_sd_start: [extra.file?'Ponowić plik od początku?':`${extra.passLabel} · uruchomić z SD?`,
        `${extra.file?`${extra.passLabel}. Sprawdź płytkę, narzędzie i mocowanie. Sterownik powtórzy wszystkie przejazdy z tego pliku.`:extra.first?(cnc.project_sd?.reusedMapId?'Czyszczenie użyje mapy Z ze Ścieżek. Sprawdź ten sam frez, mocowanie i prześwit.':'Pomiar Z jest zakończony. Sprawdź narzędzie, mocowanie i prześwit.'):'Sprawdź położenie, narzędzie i mocowanie przed kolejnym plikiem.'} Sterownik uruchomi wrzeciono. Na końcu etapu narzędzie zaparkuje około 17 mm nad PCB. Sprawdź dostępny skok Z w górę. Pozostań przy fizycznym wyłączniku.`,
        extra.file?'Ponów plik':'Start z SD', () => {
          const next=controller.cnc.value;
          return next.fresh&&next.transport==='wifi'&&next.state==='Idle'&&next.project_sd?.id===extra.cycle_id&&next.project_sd.file===extra.expected_file&&
            (extra.file?next.project_sd.phase==='review'&&next.project_sd.canRetryFile&&next.project_sd.file===extra.file:
              ['ready','waiting','upload_failed'].includes(next.project_sd.phase));
        }],
      project_sd_resume: ['Wznowić plik z karty SD?',
        'Wznowienie uruchomi ruch. Sprawdź narzędzie i pozostań przy wyłączniku maszyny.', 'Wznów plik', () => {
          const next=controller.cnc.value;
          return next.fresh&&next.transport==='wifi'&&next.state==='Hold:0'&&next.project_sd?.id===extra.cycle_id&&next.project_sd.phase==='running';
        }],
      project_sd_confirm_pass: [`Potwierdzić wykonanie pliku SD?`,
        `${extra.passLabel}. Sprawdź przy frezarce, czy plik został wykonany w całości. Potwierdzasz także, że płytka, mocowanie i narzędzie nie zostały zmienione.${extra.continues?' Po potwierdzeniu sterownik uruchomi wrzeciono i wykona następny plik. Pozostań przy fizycznym wyłączniku.':''}`,
        extra.label, () => {
          const next=controller.cnc.value, sd=next.project_sd;
          return next.connected&&next.fresh&&next.transport==='wifi'&&next.state==='Idle'&&next.probe_triggered===false&&
            sd?.id===extra.cycle_id&&sd.phase==='review'&&sd.canConfirmPass&&sd.file===extra.file;
        }],
      project_recovery_discard: ['Usunąć zapis wznowienia?', `Ukończono ${extra.finished} z ${extra.total} przejazdów. Usunięcie zapisu jest trwałe. Projekt pozostanie dostępny. Kolejny start etapu rozpocznie obróbkę od początku.`, 'Usuń zapis', () => controller.known.value && !controller.active.value && controller.cnc.value.project_recovery?.id===extra.recovery_id],
      project_recovery_measure: ['Zmierzyć Z do wznowienia?', 'Potwierdź tę samą płytkę, narzędzie, mocowanie i odniesienie X/Y. Sprawdź miedź w X0 Y0, jeśli etap ma postoje w zerze. Panel w razie potrzeby zmierzy tam Z przed siatką. Zachowa ukończone przejazdy. Obróbkę wznowisz osobno.', 'Zmierz Z', () => controller.manualReady.value && controller.cnc.value.project_recovery?.id===extra.recovery_id && !controller.cnc.value.project_recovery.remapReason],
      project_recover: ['Wznowić zapisany etap?', `${extra.returnOnly?'Wszystkie przejazdy są ukończone. Panel wykona tylko zakończenie etapu.':`Start od początku: ${extra.unit} ${extra.track}. Panel ponownie włączy wrzeciono.`} Potwierdź tę samą płytkę, narzędzie, mocowanie i zera. Pozostań przy wyłączniku.`, 'Wznów etap', () => {
        const recovery=controller.cnc.value.project_recovery;
        return controller.manualReady.value&&recovery?.id===extra.recovery_id&&!recovery.reason&&
          (!recovery.requiresReference||extra.reference_verified===true);
      }],
      profile_test_start: ['Uruchomić cały test profilu?', `Profil: ${cnc.calibration_profiles?.selected?.name}. Głębokość końcowa ${extra.depth} mm${extra.depth_passes>1?` · ${extra.depth_passes} przejścia w głąb`:''}, posuw cięcia XY ${extra.feed} mm/min, ${extra.outline_enabled===false?'bez obrysu':`obrys 1 przejazd: ${extra.outline_feed??extra.feed} mm/min, zagłębienie ${extra.outline_depth??extra.depth} mm, S${extra.outline_power??extra.power}`}, wejście Z ${extra.plunge} mm/min, wrzeciono S${extra.power}. ${extra.passes===2?'Dwa tory XY · zakładka '+extra.overlap_percent+'%.':'Jeden tor XY.'}\n\nBieżące X/Y wyznacza lokalny początek testu. Cykl ustali Z=0 (zjazd maks. ${probeNumber(limits.max_descent_mm)} mm), zmierzy siatkę 3×3 na polu 5 × 5 mm (zjazd sondy w punkcie maks. ${probeNumber(localLimit)} mm, posuw sondowania ${probeFeed} mm/min), a następnie automatycznie uruchomi wrzeciono i wyfrezuje cztery paski miedzi${extra.outline_enabled===false?'':' i płytki obrys kwadratu'}. Zapewnij świeżą miedź pod całym polem, wyłączone wrzeciono przed pomiarem i przewód poza obszarem ruchu. Sonda na obudowie wrzeciona pozostaje podłączona. Pozostań przy wyłączniku.`, 'Uruchom cały test', () => controller.manualReady.value && controller.cnc.value.probe_triggered === false],
      profile_test_prepare: ['Zmierzyć 9 punktów testu profilu?', `Profil: ${cnc.calibration_profiles?.selected?.name}. Obszar ${Number(extra.area_width).toFixed(2)} × ${Number(extra.area_height).toFixed(2)} mm. ${extra.new_session ? 'Początek: aktualne X/Y.' : 'Kolejne świeże pole w Y.'}\n\nSiatka 3×3. Istniejące Z=0 pozostaje bez zmian. Posuw sondowania ${probeFeed} mm/min, maks. zjazd ${probeNumber(localLimit)} mm. Wyłącz wrzeciono, sprawdź sondę i świeżą miedź pod całym polem. Frezowanie wymaga osobnego potwierdzenia.`, 'Zmierz 9 punktów', () => controller.manualReady.value && controller.cnc.value.probe_triggered === false],
      profile_test_cut: ['Wykonać test wybranego profilu?', `Profil: ${cnc.calibration_profiles?.selected?.name}. Głębokość końcowa ${extra.depth} mm${extra.depth_passes>1?` · ${extra.depth_passes} przejścia w głąb`:''}, XY ${extra.feed}, Z ${extra.plunge} mm/min, wrzeciono S${extra.power}.\n\nPole 5 × 5 mm. Dwa paski poziome i dwa pionowe, po 0,3 i 0,5 mm w każdym kierunku. Test obejmuje też jeden tor obrysu. Aktualna mapa 9 punktów Z zostanie uwzględniona. Sprawdź przewód sondy na obudowie wrzeciona poza obszarem ruchu. Pozostań przy fizycznym wyłączniku.`, 'Frezuj test profilu', () => controller.manualReady.value && controller.cnc.value.calibration?.mode === 'profile_test' && controller.cnc.value.calibration?.map?.valid && controller.cnc.value.calibration?.session === extra.session],
      connect: ['Połączyć CNC?', 'Upewnij się, że frezarka stoi, wrzeciono jest wyłączone i jesteś przy stanowisku.', 'Połącz CNC', () => controller.connectReady.value && !controller.cnc.value.connected],
      disconnect: ['Rozłączyć CNC?', 'Frezarka musi być bezczynna, a wrzeciono fizycznie wyłączone.', 'Rozłącz CNC', () => controller.manualReady.value],
      job_start: ['Uruchomić program?', `${job.name}\n\nPosuw cięcia XY: ${originalFeed ? 'według pliku' : `${fileFeed} mm/min`}. Zagłębianie Z i rampy: według pliku.\n${surfaceReady && useSurfaceMap ? 'Kompensacja Z: aktualna mapa powierzchni.' : 'Program BEZ kompensacji powierzchni Z.'}\nSprawdź narzędzie, zakres, mocowania, zero materiału i prześwit. Sprawdź przewód sondy poza obszarem ruchu. Program może uruchomić wrzeciono. Pozostań przy wyłączniku.`, 'Uruchom program', () => controller.manualReady.value && controller.job.value.id === id],
      surface_start: ['Zmierzyć powierzchnię PCB?', `${job.name}\n\nPierwszy zjazd Z: maks. ${probeNumber(referenceDistance)} mm. Następnie ${extra.perimeterOnly ? 8 : extra.columns * extra.rows} punktów siatki: zjazdy maks. ${probeNumber(Math.min(localLimit, 1+Number(extra.below)))} mm, posuw Z ${probeFeed} mm/min.\nWyłącz wrzeciono. Aktualny punkt i cała siatka muszą leżeć nad miedzią. Sprawdź uchwyty i miejsce na podniesienie frezu. Pomiar ustawi zero Z; X/Y pozostaną bez zmian.`, 'Rozpocznij pomiar', () => controller.manualReady.value && controller.cnc.value.probe_triggered === false && controller.job.value.id === id],
      job_resume: ['Wznowić program?', 'Wznowienie uruchomi ruch narzędzia. Sprawdź maszynę, narzędzie i wrzeciono.', 'Wznów program', () => controller.known.value && controller.cnc.value.connected && controller.cnc.value.fresh && controller.job.value.state === 'paused' && controller.job.value.id === id],
      zero_xy: ['Ustawić zero X/Y?', 'Aktualna pozycja zostanie zapisana jako zero materiału. Polecenie nie przesuwa osi.', 'Ustaw zero', () => controller.manualReady.value],
      zero_z: ['Ustawić zero Z?', 'Aktualna wysokość zostanie zapisana jako powierzchnia materiału. Uwzględnij grubość papieru, jeśli był używany. Polecenie nie przesuwa osi.', 'Ustaw zero', () => controller.manualReady.value],
      probe_start: ['Ustawić zero Z sondą?', `Frez zjedzie maksymalnie ${probeDistance} mm z posuwem ${probeFeed} mm/min. Kontakt bezpośrednio z miedzią ustawi Z=0, potem frez podniesie się do Z=1 mm. Nie używaj dodatkowej płytki pomiarowej. Wyłącz wrzeciono. Pozostań przy wyłączniku.`, 'Rozpocznij sondowanie Z', () => controller.manualReady.value && controller.cnc.value.probe_triggered === false],
      spindle_on: ['Włączyć wrzeciono?', `Wartość S: ${power} / 1000. Usuń ręce i luźne przedmioty ze strefy pracy. To skala sterownika, nie pomiar RPM.`, 'Włącz wrzeciono', () => controller.manualReady.value],
    };
    const definition = definitions[action];
    if (!definition) return;
    if (action === 'profile_test_start' && extra.cut_plan?.length) {
      const [,setup] = definition[1].split('\n\n',2);
      const passes = (label,rows)=>rows.map((row,index)=>`${label} ${index+1} · ${formatPassSettings(row)}`).join('\n');
      definition[1] = [
        `Profil: ${cnc.calibration_profiles?.selected?.name}. Całkowita głębokość ścieżek ${probeNumber(extra.depth)} mm.`,
        passes('Ścieżki',extra.cut_plan),
        extra.outline_enabled===false?'Obrys wyłączony.':passes('Obrys',extra.outline_plan||[]),
        `Wejście Z ${extra.plunge} mm/min. ${extra.passes===2?`Dwa tory XY · zakładka ${extra.overlap_percent}%.`:'Jeden tor XY.'}`,
        ...(extra.millingTime?[`Szacowany czas frezowania: ${extra.millingTime}.`]:[]),
        '',setup,
      ].join('\n');
    }
    if (action.startsWith('profile_test_')) payload.confirmed = true;
    if (action === 'profile_delete') payload.confirmed = true;
    if (['project_recover','project_recovery_discard','project_recovery_measure'].includes(action)) payload.confirmed = true;
    if (startsProbe)
      definition[1] += '\n\nPrzed pomiarem Z upewnij się, że styk sondy działa i przewód jest poza obszarem ruchu.';
    if (action === 'profile_update' && extra.source==='clear_calibration') payload.confirmed = true;
    if (['profile_test_start','profile_test_prepare','profile_test_cut','surface_start'].includes(action) ||
        action === 'job_start') definition[1] += `\n${travelText}`;
    if (action === 'job_start' && !job.pcb_flow) definition[1] += ' Jeżeli plik NC wymaga większego prześwitu, panel zachowa wyższą wartość.';
    if (action.startsWith('job_')) Object.assign(payload, {job_id: id, confirmed: true});
    if (action === 'job_start' && surfaceReady && useSurfaceMap) payload.surface_map_id = cnc.surface_map.id;
    if (action === 'job_start' && !originalFeed) payload.xy_feed = Number(fileFeed);
    if (action === 'job_start' && useServiceDepth && cnc.calibration?.profile) {
      payload.service_depth = true;
      payload.expected_depth = cnc.calibration.profile.depth;
      definition[1] += `\nProfil serwisowy: głębokość ${cnc.calibration.profile.depth} mm. Tylko pliki z jednym poziomem cięcia, bez ramp.`;
    }
    if (action === 'surface_start') {Object.assign(payload, {job_id:id, confirmed:true, position:[...cnc.position]});setUseSurfaceMap(true);}
    if (action === 'spindle_on') {if (!powerValid) return; payload.power = Number(power);}
    if (action === 'probe_start') {if (!probeReady) return; Object.assign(payload, {confirmed: true, distance: Number(probeDistance), position: [...cnc.position]});}
    opener.current = document.activeElement;
    setRequest({payload, title: definition[0], description: definition[1], details, label: definition[2], valid: definition[3], execute,
      bottomSheet:deletingProfile, checks:park?.checks,
      profilePage:mobile&&tab==='profiles'&&action.startsWith('profile_')&&!deletingProfile,
      stationRuns:startsProbe||(action==='project_sd_confirm_pass'&&extra.continues)||['project_execute','project_measure','project_recover','project_sd_start','project_sd_resume','job_start','job_resume','job_pass_start','profile_test_cut','profile_test_finish','service_cut'].includes(action),
      before: controller.snapshot()});
  }
  function clearConfirmation(){
    const previous=opener.current;
    opener.current=null;
    setRequest(null);
    return previous;
  }
  function close(){
    const previous=clearConfirmation();
    if(!previous)return;
    requestAnimationFrame(()=>{
      if(previous.isConnected&&previous.getClientRects().length&&!previous.closest('[hidden]')&&
          !shell.current?.querySelector('dialog[open]'))previous.focus({preventScroll:true});
    });
  }
  async function confirm(transport,checked={}) {
    const current = request;
    if(!current)return;
    const payload = current.payload.action==='connect' ? {...current.payload,transport,log_usb:true} :
      current.checks?{...current.payload,...checked}:current.payload;
    clearConfirmation();
    await controller.confirmedSend(payload,current.before,current.valid,current.execute);
  }
  async function upload(event) {
    const file = event.currentTarget.files?.[0];
    if (!file) return;
    try {if (file.size > 1024 * 1024) throw new Error('Maksymalny rozmiar pliku to 1 MiB'); await controller.send({action: 'job_load', name: file.name, content: await file.text()});}
    catch (cause) {controller.error(`Nie wczytano pliku: ${cause.message}`);}
    finally {if (inputRef.current) inputRef.current.value = '';}
  }
  function tabKey(event, index) {
    let next;
    if (event.key === 'ArrowRight' || event.key === 'ArrowDown') next = (index + 1) % tabs.length;
    else if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') next = (index + tabs.length - 1) % tabs.length;
    else if (event.key === 'Home') next = 0;
    else if (event.key === 'End') next = tabs.length - 1;
    else return;
    event.preventDefault(); openTab(tabs[next].id); document.getElementById(`tab-${tabs[next].id}`).focus({preventScroll:true});
  }
  function openTab(id){
    if(id!==tab&&request)clearConfirmation();
    if(id!=='profiles'&&profileDiscard)setProfileDiscard(false);
    setTab(id);
  }
  function openZero(from){setZeroReturn(from);setTab('zero');}
  function openProfiles(kind='isolation',fromProject=false){
    setProfileKind(kind);
    if(mobile&&(!profilePath.length||fromProject&&!profileDirty))setProfilePath([{id:kind,title:mobileProfiles[kind]?.label||'Profile'}]);
    setTab('profiles');
  }
  function openSettings(probe=false){
    if(mobile){setSettingsProbe(probe);setSettingsOpened(true);return;}
    if(tab==='settings'&&!probe)setTab(previousTool.current);
    else if(tab!=='settings'){previousTool.current=tab;setTab('settings');}
    if(probe)requestAnimationFrame(()=>document.getElementById('probe-setting-max')?.focus());
  }
  const currentProfilePage=profilePath.at(-1)||{id:'hub',title:'Profile'};
  function popProfilePage(){
    setProfileDiscard(false);
    setProfilePath(path=>path.slice(0,-1));
  }
  function backProfile(){
    if(profileDiscard){setProfileDiscard(false);return;}
    if(request?.profilePage){close();return;}
    if(profileDirty&&['vbit-edit','process-edit'].includes(currentProfilePage.id)){
      setProfileDiscard(true);
      return;
    }
    popProfilePage();
  }
  function discardProfile(){
    setProfileDirty(false);
    popProfilePage();
  }
  const shownTab=mobile&&tab==='zero'?zeroReturn:mobile&&tab==='settings'?previousTool.current:tab;
  useLayoutEffect(()=>{if(toolScroll.current)toolScroll.current.scrollTop=0;},[shownTab]);
  const showingProfiles=mobile&&shownTab==='profiles';
  const profileConfirmation=showingProfiles&&!!request?.profilePage;
  const profileAux=profileConfirmation||profileDiscard;
  const mechanicalProfile=['outline','drilling'].includes(profilePath[0]?.id);
  const scrollProfile=mechanicalProfile||currentProfilePage.id==='calibration';
  const profileCloseLabel=showingProfiles&&!profileAux&&scrollProfile
    ? mechanicalProfile?'Zamknij widok profilu':'Zamknij kalibrację'
    : undefined;
  const profileTitle=showingProfiles&&profilePath.length
    ? profileConfirmation?request.title:profileDiscard?'Odrzucić zmiany?':currentProfilePage.title
    : undefined;
  const profileNav={
    current:currentProfilePage,screen:currentProfilePage,kind:profilePath[0]?.id,
    setDirty:setProfileDirty,back:backProfile,
    open:(id,title,data)=>setProfilePath(path=>[...path,{id,title,...data}]),
    home:(depth=1)=>setProfilePath(path=>path[0]?.id===profilePath[0]?.id?path.slice(0,depth):path),
  };
  const mainBack=showingProfiles&&profilePath.length?backProfile:
    mobile&&shownTab==='file'&&workspace?.packageId&&!projectBrowsing?()=>setProjectBrowsing(true):undefined;
  const zeroPanel=<ZeroPanel controller={controller} cnc={cnc} ask={ask} distance={probeDistance} onDistance={setProbeDistance} maxDistance={limits.max_descent_mm} feed={probeFeed} reason={probeReason}/>;
  const manualPanel=<>
    {!mobile&&<div class="button-row"><button type="button" class="text-button" onClick={()=>setManualFile(false)}>Powrót do projektów</button><ProfileBar controller={controller} cnc={cnc}/></div>}
    {mobile&&<ProfileBar controller={controller} cnc={cnc}/>}
    <FilePanel controller={controller} job={job} cnc={cnc} free={free} manual={manual} request={request} inputRef={inputRef} upload={upload} phase={jobPhase} onPhase={setJobPhase} fileFeed={fileFeed} onFeed={setFileFeed} originalFeed={originalFeed} onOriginal={setOriginalFeed} feedValid={fileFeedValid} surfaceReady={surfaceReady} surfaceSettings={surfaceSettings} onSurfaceSettings={setSurfaceSettings} useMap={useSurfaceMap} onUseMap={setUseSurfaceMap} ask={ask} onOpenZero={()=>openZero('file')} onOpenProfiles={openProfiles}/>
    {job.id && cnc.calibration?.profile && !cnc.calibration_profiles?.selected?.model && <label class="service-check"><input id="file-service-depth" type="checkbox" disabled={!free || !!request} checked={useServiceDepth} onChange={event => setUseServiceDepth(event.currentTarget.checked)}/>Użyj zagłębienia z Serwisu: {cnc.calibration.profile.depth.toFixed(2)} mm · jeden poziom cięcia, bez ramp</label>}
  </>;
  const spindlePanel=<>
    <ParameterField commitOnBlur id="spindle-power" label="Ustawienie wrzeciona · S" value={power} onChange={setPower} options={[100,200,300,400,500,600,700,800,900,1000]} min={1} max={1000} disabled={!manual} format={v=>`S${v} · ${v/10}%`} help="S1000 to pełna skala sterownika; S300 to 30%. To nie jest pomiar obrotów RPM."/>
    <input id="spindle-range" type="range" aria-label="Ustawienie wrzeciona suwakiem" min="1" max="1000" step="1" value={powerValid ? power : 1} disabled={!manual} onChange={event => setPower(event.currentTarget.value)}/>
    <div class="button-row spindle-actions"><Button class="primary" icon={IconPlayerPlay} disabled={!manual || !powerValid} onClick={() => ask('spindle_on')}>Włącz</Button><Button icon={IconPlayerStop} disabled={!manual} onClick={() => controller.send({action: 'spindle_off'})}>Wyłącz</Button></div>
    <p class="hint">Zmiana ustawienia nie uruchamia wrzeciona. S określa procent skali sterownika.</p>
  </>;
  const jobActions=<div class="job-actions">
    <div class="job-progress"><div class="progress-label"><span>Postęp</span><span>{job.acknowledged || 0} / {job.total || 0}</span></div><progress id="job-progress" max={job.total || 1} value={job.acknowledged || 0} aria-label="Polecenia przyjęte przez sterownik"/>{controller.active.value && <small>Posuw cięcia XY: {job.xy_feed ? job.xy_feed + ' mm/min' : 'według pliku'}</small>}</div>
    <div class="execution-buttons"><Button id="job-start" class="primary" icon={IconPlayerPlay} disabled={!flowStartReady || !manual || !job.id || jobPhase !== 'cut' || (!originalFeed && !fileFeedValid)} title={!manual ? 'Start wymaga połączonego CNC w stanie bezczynności' : jobPhase !== 'cut' ? 'Przejdź do Frezowania' : 'Start po potwierdzeniu parametrów'} onClick={() => ask('job_start')}>{controller.pending.value === 'job_start' ? 'Uruchamianie…' : 'Start frezowania'}</Button><Button id="job-pause" title={controller.active.value ? 'Pauza nie wyłącza wrzeciona' : 'Pauza dostępna podczas pracy programu'} icon={job.state === 'paused' ? IconPlayerPlay : IconPlayerPause} disabled={!controller.known.value || !cnc.connected || !cnc.fresh || !['running','draining','paused'].includes(job.state)} onClick={() => job.state === 'paused' ? ask('job_resume') : controller.send({action: 'job_pause', job_id: job.id},true)}>{job.state === 'paused' ? 'Wznów' : 'Pauza'}</Button><Button id="job-stop" class="stop" icon={IconPlayerStop} disabled={!controller.known.value || !controller.active.value} onClick={() => controller.send({action: controller.probing.value ? 'probe_stop' : 'job_stop'},true)}>Stop</Button></div>
  </div>;
  const jogActive=cnc.connected&&(cnc.state==='Jog'||controller.pending.value==='jog');
  const stop=controller.active.value
    ? {label:'Przerwij zadanie',disabled:!controller.known.value,run:()=>controller.send({action:controller.probing.value?'probe_stop':'job_stop'},true)}
    : jogActive?{label:'Przerwij ruch',disabled:!controller.known.value,run:()=>controller.send({action:'jog_cancel'},true)}:null;
  const settingsOpen=mobile?settingsOpened||tab==='settings':tab==='settings';
  return <MobileLayoutContext.Provider value={mobile}><MobileStopContext.Provider value={stop}><main ref={shell} class={`shell compact ${mobile?'mobile-panel':''} ${cameraOpen?'camera-open':'camera-closed'} phase-${jobPhase}`}>
    <Header mobile={mobile} back={mainBack} profileCloseLabel={profileCloseLabel} screenTitle={profileTitle} preparing={projectPreparing} onRequest={ask} cameraOpen={cameraOpen} onCamera={()=>setCameraOpen(!cameraOpen)} settingsOpen={settingsOpen}
      onSettings={()=>openSettings()}/>
    {mobile&&<div class="pull-refresh-hint" hidden={!pullHint} data-ready={pullHint==='ready'} role="status">
      <IconRefresh size={18} aria-hidden="true"/>{{ready:'Puść, aby odświeżyć',pulling:'Przeciągnij, aby odświeżyć',refreshing:'Odświeżanie danych…'}[pullHint]}
    </div>}
    <div class="workspace" key="workspace">
      <nav class="tabs" role="tablist" aria-label="Narzędzia operatora">{tabs.map((item,index) => <button id={`tab-${item.id}`} role="tab" type="button" aria-selected={shownTab === item.id} aria-controls={`tool-${item.id}`} tabIndex={shownTab === item.id || (!tabs.some(item=>item.id===shownTab)&&index===0) ? 0 : -1} onClick={() => openTab(item.id)} onKeyDown={event => tabKey(event,index)}><item.icon size={20} aria-hidden="true"/><span>{mobile&&item.id==='file'?'Projekty':item.label}</span></button>)}</nav>
      <section class="operator panel"><div class="tool-scroll" ref={toolScroll}>
        <section id={`tool-${shownTab}`} role="tabpanel" aria-labelledby={shownTab==='zero'?undefined:`tab-${shownTab}`} aria-label={shownTab==='zero'?'Ręczne zero i sonda':undefined} tabIndex={0}>
          {shownTab==='zero'&&<><button type="button" class="text-button" onClick={()=>setTab(zeroReturn)}>{zeroReturn==='move'?'Powrót do ruchu':'Powrót do pliku'}</button>{zeroPanel}</>}
          <div hidden={shownTab!=='file'||!mobile&&manualFile}><ProjectPanel controller={controller} ask={ask} onManual={()=>setManualFile(true)} onPreparing={setProjectPreparing} onMove={()=>openTab('move')} onOpenProfiles={kind=>openProfiles(kind,true)} onProbeSettings={()=>openSettings(true)} mobile={mobile} mobileBrowsing={projectBrowsing} onMobileBrowsing={setProjectBrowsing} visible={tab==='file'&&!manualFile} refreshRevision={projectRefresh}/></div>
          {!mobile&&tab==='file'&&manualFile&&manualPanel}
          {shownTab==='move'&&<div class={mobile?'mobile-move':undefined}>
            <JogPanel controller={controller} cnc={cnc} step={step} onStep={setStep} customStep={customStep} onCustomStep={setCustomStep} feed={feed} onFeed={setFeed} mobile={mobile} positions={mobile&&<Positions cnc={cnc}/>}/>
            {mobile?<><MobileRow label="Zero i sonda" icon={IconFocus2} expanded={tab==='zero'} onClick={()=>openZero('move')}/>
              <MobileDisclosure label="Wrzeciono" icon={IconRotateClockwise} value={powerValid?`S${power}`:undefined}>{spindlePanel}</MobileDisclosure>
            </>:<><button type="button" class="text-button" onClick={()=>openZero('move')}>Ręczne zero i sonda</button>
              <Disclosure title="Wrzeciono" className="movement-spindle">{spindlePanel}</Disclosure></>}
          </div>}
          {!mobile&&shownTab==='profiles'&&<ProfileHub controller={controller} cnc={cnc} ask={ask} kind={profileKind} onKindChange={setProfileKind}/>}
          {mobile&&(showingProfiles||profilePath.length>0)&&<div class="mobile-profile-frame" hidden={!showingProfiles}>
            <ProfileNavigation.Provider value={profileNav}>
              <div class="mobile-profile-body" hidden={profileAux}>
                <MobilePages open={showingProfiles&&!profileAux} pageKey={currentProfilePage.id} bodyClass="mobile-profile-content"
                  scrollable={scrollProfile}>
                  <ProfileHub controller={controller} cnc={cnc} ask={ask}/>
                </MobilePages>
              </div>
              {profileConfirmation&&<div class="mobile-profile-body">
                <Confirmation request={request} onClose={close} onConfirm={confirm} mobile page/>
              </div>}
              {showingProfiles&&profileDiscard&&<div class="mobile-profile-body">
                <div class="profile-confirmation">
                  <p>Niezapisane ustawienia tego profilu zostaną odrzucone.</p>
                  <div class="button-row"><Button onClick={()=>setProfileDiscard(false)}>Kontynuuj edycję</Button>
                    <Button class="primary" onClick={discardProfile}>Odrzuć zmiany</Button></div>
                </div>
              </div>}
            </ProfileNavigation.Provider>
          </div>}
          {!mobile&&tab==='settings'&&<ProbeSettingsPanel controller={controller} cnc={cnc}/>}
        </section>
      </div></section>
      {!mobile&&cameraOpen&&<aside id="camera-aside" class="machine-preview"><Camera/></aside>}
      {!mobile&&tab==='file'&&manualFile&&jobActions}
    </div>
    {mobile?<><MobileSheet title="Kamera" open={cameraOpen} onClose={()=>setCameraOpen(false)}>{cameraOpen&&<div id="camera-aside"><Camera/></div>}</MobileSheet>
      <ProbeSettingsPanel controller={controller} cnc={cnc} mobile open={settingsOpen} focusProbe={settingsProbe}
        onClose={()=>{setSettingsOpened(false);if(tab==='settings')setTab(previousTool.current);}}/>
      <MobileSheet title="Zero i sonda" open={tab==='zero'} onClose={()=>setTab(zeroReturn)}>{tab==='zero'&&zeroPanel}</MobileSheet>
      <MobileSheet title="Plik NC" open={tab==='file'&&manualFile} onClose={()=>setManualFile(false)}>
        {manualFile&&(tab==='file'||tab==='zero')&&<>{manualPanel}{jobActions}</>}
      </MobileSheet>
    </>:<footer class="safety"><IconPower size={22} aria-hidden="true"/><p>W razie niebezpieczeństwa użyj fizycznego wyłącznika maszyny.</p></footer>}
    {request&&!profileConfirmation&&<Confirmation request={request} onClose={close} onConfirm={confirm} mobile={mobile}/>}
  </main></MobileStopContext.Provider></MobileLayoutContext.Provider>;
}
render(<App/>, document.getElementById('app'));
