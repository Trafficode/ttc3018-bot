import {IconFileCode, IconFolder, IconFocus2, IconEye, IconChevronDown} from '@tabler/icons-preact';
import {SurfacePlan,SurfacePreview} from './SurfacePlan.jsx';
import {Disclosure} from './FieldHelp.jsx';
import {surfaceHeights} from './surface-plan.js';
import {LibraryPicker} from './LibraryPicker.jsx';
import {ActivePcbFlow} from './PcbFlow.jsx';

export function FilePanel({controller, job, cnc, free, manual, request, inputRef, upload, phase, onPhase, surfaceReady, surfaceSettings, onSurfaceSettings, ask, onOpenZero,onOpenProfiles}) {
  const locked = !free || !!request;
  const guided = job.pcb_flow?.projectSetupId && ['drilling','outline'].includes(job.pcb_flow.kind);
  const heights = surfaceHeights(surfaceReady ? cnc.surface_map : null);
  const profile = cnc.calibration_profiles?.selected;
  const profileMatches = profile?.model ? job.cam_profile?.fingerprint === profile.fingerprint && job.cam_profile?.id === profile.id : !job.cam_profile;
  const spread = heights.min === null ? null : (heights.max - heights.min).toLocaleString('pl-PL', {maximumFractionDigits:3});
  return <>
    <p class="pcb-next">Pliki NC służą do podglądu i pomiarów. Obróbkę z karty SD uruchom w Projektach.</p>
    {!guided&&<ActivePcbFlow controller={controller} locked={locked} onOpenZero={onOpenZero} onPrepare={()=>{onPhase('prepare');requestAnimationFrame(()=>document.getElementById('surface-heading')?.scrollIntoView({block:'start'}));}}/>}
    <LibraryPicker controller={controller} locked={locked} onOpenProfiles={onOpenProfiles}/>
    <div class="file-choice"><IconFileCode size={23}/><div class="file-name"><strong>{job.name || 'Nie wybrano pliku'}</strong><small>{job.name ? `${job.total} poleceń · F ≤ ${job.max_feed} mm/min · S ≤ ${job.max_power}` : 'G-code · do 1 MiB'}</small></div><button type="button" disabled={locked} title={locked ? 'Poczekaj na zakończenie zadania lub pomiaru' : 'Wczytaj program G-code'} onClick={() => inputRef.current.click()}><IconFolder size={17}/>Wybierz plik</button><input ref={inputRef} id="job-file" class="file-input" type="file" accept=".nc,.ngc,.gcode,.tap" disabled={locked} onChange={upload}/></div>
    {guided?<p class="pcb-next">Wróć do zakładki Projekty. Pomiar narzędzia nastąpi przy starcie etapu.</p>:job.id ? <>
      {phase==='cut' && cnc.surface_map?.valid && <Disclosure title="Mapa powierzchni Z"><SurfacePreview job={job} map={cnc.surface_map}/></Disclosure>}
      <p class="file-profile">Profil CAM · {job.cam_profile ? (profileMatches ? profile.name : 'inny profil') : 'Domyślny · bez korekt'}</p>
      <div class="job-phases" role="group" aria-label="Etap pracy z plikiem"><button type="button" aria-pressed={phase === 'prepare'} disabled={controller.active.value && !controller.probing.value} onClick={() => onPhase('prepare')}><IconFocus2 size={17}/>Pomiar Z</button><button type="button" aria-pressed={phase === 'cut'} disabled={controller.probing.value} onClick={() => onPhase('cut')}><IconEye size={17}/>Dane pliku</button></div>
      {phase === 'prepare' ? (job.pcb_flow?.kind==='drilling' ? <section class="pcb-next"><strong>Nowe zero Z dla tego wiertła</strong><p>Pomiar jednego punktu na nieobrobionej, ciągłej miedzi ramy. Nie zmieniaj zera X/Y.</p><button type="button" disabled={locked} onClick={onOpenZero}>Przejdź do pomiaru zera Z</button></section> : <SurfacePlan job={job} settings={surfaceSettings} probeLimits={cnc.probe_settings} onChange={onSurfaceSettings} locked={locked} canProbe={manual && cnc.probe_triggered === false && Array.isArray(cnc.position)} map={cnc.surface_map} onStart={params => ask('surface_start',params)} onStop={() => controller.send({action:'probe_stop'},true)} canStop={controller.known.value && controller.probing.value}/>) : <div class="cut-settings">
        <h2>Parametry pliku</h2>
        <div class="setting-row"><span>Maks. posuw</span><strong>{job.max_feed} mm/min</strong></div>
        <div class="setting-row z-feed"><span>Zagłębianie Z</span><strong>{job.z_feeds?.length ? job.z_feeds.join(' / ') + ' mm/min' : 'Według pliku'}</strong><small>z pliku · rampy bez zmian</small></div>
        {surfaceReady&&<div class="setting-row map-summary"><span>Mapa powierzchni Z</span><strong>{spread === null ? 'Gotowa' : `ΔZ ${spread} mm`}</strong></div>}
        {job.bounds_mm && <details class="job-extent"><summary><strong>Obszar obróbki</strong><small>z pliku</small><IconChevronDown size={15}/></summary><div>{['X','Y','Z'].map(axis => `${axis}: ${job.bounds_mm[axis].map(value => value == null ? '—' : value.toFixed(3)).join(' … ')} mm`).join(' · ')}</div></details>}
        <button type="button" disabled={locked} onClick={() => controller.send({action:'job_clear'})}>Usuń plik</button>
      </div>}
    </> : <p class="empty-file">Wczytaj plik .nc, .ngc, .gcode lub .tap. Parametry i mapa powierzchni pojawią się po sprawdzeniu programu.</p>}
  </>;
}
