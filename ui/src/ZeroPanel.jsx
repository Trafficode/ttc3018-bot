import {useContext} from 'preact/hooks';
import {ParameterField} from './ParameterField.jsx';
import {FieldHelp,HelpNotes} from './FieldHelp.jsx';
import {MobileLayoutContext} from './MobileSheet.jsx';

export function ZeroPanel({controller,cnc,ask,distance,onDistance,maxDistance=10,feed,reason}) {
  const manual=controller.manualReady.value;
  const mobile=useContext(MobileLayoutContext);
  const afterProbe=<p class="hint">Po wykryciu miedzi ustawiane jest Z=0, a frez podnosi się do Z=1 mm. Zapewnij prześwit w górę. Przed frezowaniem zdejmij krokodylek z narzędzia.</p>;
  return <><h2>Zero materiału</h2><HelpNotes id="manual-zero-guide" label="Ustawianie ręczne"><p class="hint">Ustaw frez w punkcie odniesienia. Dla Z uwzględnij grubość papieru.</p></HelpNotes><div class="button-row"><button type="button" disabled={!manual} onClick={()=>ask('zero_xy')}>Zero X / Y</button><button type="button" disabled={!manual} onClick={()=>ask('zero_z')}>Zero Z ręcznie</button></div>
  <section class="zero-probe"><div class="stage-section-line"><h3>Automatyczne zero Z</h3>
    {mobile&&<FieldHelp id="automatic-zero-guide" label="Pomiar sondą"><p>Frez dotyka bezpośrednio miedzi PCB.</p>{afterProbe}</FieldHelp>}
  </div><p>{mobile?'Wyłącz wrzeciono przed pomiarem.':'Frez dotyka bezpośrednio miedzi PCB. Wrzeciono musi być wyłączone.'}</p><p id="probe-check" class="probe-check">{cnc.probe_triggered===true?'Obecnie: STYK — rozewrzyj sondę.':cnc.probe_triggered===false?'Obecnie: brak styku.':'Oczekiwanie na odczyt wejścia.'}</p>
  <div class="probe-inputs"><ParameterField commitOnBlur id="probe-distance" label="Zjazd dla tego pomiaru · mm" value={distance} onChange={onDistance} options={[.1,.2,.5,1,2,3,5,maxDistance].filter(value=>value<=maxDistance)} min={.1} max={maxDistance} step={.1} disabled={!manual} help={`Limit stanowiska: ${maxDistance} mm. Sonda zatrzyma się po wykryciu styku.`}/><p class="hint">Posuw sondowania Z: {feed} mm/min · ustawienia stanowiska.</p></div>
  <p id="probe-ready-reason" class={reason?'service-hint':'profile-saved'} role="status">{reason||'Gotowe — można uruchomić automatyczne ustawienie zera Z.'}</p><div class="button-row"><button id="probe-start" class="primary" type="button" disabled={!!reason} onClick={()=>ask('probe_start')}>Ustaw zero Z sondą</button><button id="probe-stop" class="stop" type="button" disabled={!controller.known.value||!controller.probing.value} onClick={()=>controller.send({action:'probe_stop'},true)}>Przerwij sondę</button></div>{!mobile&&afterProbe}</section></>;
}
