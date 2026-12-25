import {probeNumber} from './probe-settings.js';

// Stream checkpoints from older installations remain readable. They do
// not represent an uploaded SD file and cannot be resumed as one.
export function ProjectRecovery({controller,recovery,ask}) {
  const title={isolation:'Ścieżki',cleanup:'Czyszczenie',drilling:'Otwory',outline:'Obrys'}[recovery.stage];
  return <section class="project-recovery-card" aria-label="Przerwany etap">
    <h3>{title} · archiwalny zapis</h3>
    <p role="status">Ukończone przejazdy <strong>{recovery.finished} z {recovery.total}</strong>.</p>
    <p>Ten etap był wysyłany bezpośrednio z RPi. Zachowaj informację o postępie przed usunięciem zapisu. Nową obróbkę przygotujesz z karty SD.</p>
    <details><summary>Szczegóły przerwania</summary>
      {recovery.detail&&<p>{recovery.detail}</p>}
      <p>Punkt odniesienia X/Y · {recovery.referenceXY.map(probeNumber).join(' / ')} mm</p>
    </details>
    <button type="button" disabled={!controller.known.value||controller.active.value||!!controller.pending.value}
      onClick={()=>ask('project_recovery_discard',{recovery_id:recovery.id,finished:recovery.finished,total:recovery.total})}>
      Usuń zapis wznowienia
    </button>
  </section>;
}
