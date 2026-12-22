import {useEffect,useState} from 'preact/hooks';
import {probeNumber} from './probe-settings.js';

const units={isolation:'tor',cleanup:'tor',drilling:'otwór',outline:'przejazd'};

export function ProjectRecovery({controller,recovery,ask,onMove}) {
  const [verified,setVerified]=useState(false);
  useEffect(()=>setVerified(false),[recovery.id,controller.cnc.value.connected]);
  const unit=units[recovery.stage];
  const reference=recovery.referenceXY.map(probeNumber).join(' / ');
  const data={recovery_id:recovery.id,track:recovery.track,unit,returnOnly:recovery.returnOnly};
  const canResume=controller.manualReady.value&&!recovery.reason&&(!recovery.requiresReference||verified);
  return <section class="project-recovery-card" aria-label="Wznowienie etapu">
    <h3>Przerwany etap · {{isolation:'Ścieżki',cleanup:'Czyszczenie',drilling:'Otwory',outline:'Obrys'}[recovery.stage]}</h3>
    <p role="status">Ukończone przejazdy: <strong>{recovery.finished} z {recovery.total}</strong>. {recovery.returnOnly?'Pozostało zakończenie etapu.':`Następny ${unit}: ${recovery.track}. Przerwany przejazd rozpocznie się od początku.`}</p>
    {recovery.reason&&<p>{recovery.reason}</p>}
    {recovery.requiresReference&&!recovery.reason&&<label class="profile-confirm-measurement">
      <input type="checkbox" checked={verified} onChange={event=>setVerified(event.currentTarget.checked)}/>
      Potwierdzam położenie płytki, zero X/Y i odniesienie Z.
    </label>}
    <div class="recovery-actions"><button type="button" class="primary" disabled={!canResume}
      onClick={()=>ask('project_recover',{...data,reference_verified:verified})}>
      {recovery.returnOnly?'Dokończ etap':`Wznów · ${unit} ${recovery.track}`}
    </button>
    <button type="button" disabled={!controller.known.value||controller.active.value||!!controller.pending.value}
      onClick={()=>ask('project_recovery_discard',{...data,finished:recovery.finished,total:recovery.total})}>Usuń zapis wznowienia</button></div>
    <details><summary>Pomiar Z i szczegóły przerwania</summary>
      {recovery.detail&&<p>Ostatnie zdarzenie: {recovery.detail}</p>}
      <p>Punkt odniesienia X/Y: {reference} mm. Nowy pomiar zachowa postęp.</p>
      {recovery.remapReason&&<p>{recovery.remapReason}</p>}
      <div class="stage-secondary"><button type="button" disabled={!controller.manualReady.value||!!recovery.remapReason}
        onClick={()=>ask('project_recovery_measure',{...data,reference_verified:true})}>Zmierz Z do wznowienia</button>
      {onMove&&<button type="button" class="text-button" onClick={onMove}>Przejdź do Ruchu</button>}</div>
    </details>
  </section>;
}
