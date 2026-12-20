// Coordinates and the exact boundary come from the server.
export function parkAction(sd) {
  const plan=sd?.parkRecovery;
  if(!sd?.active||!plan||!['mark','restore','verify'].includes(plan.mode))return null;
  const {mode,file,nextFile,mapId,witnessId,position,first,last,next}=plan;
  const marking=mode==='mark',verifying=mode==='verify';
  const label=marking?'Zapisz postój':verifying?'Sprawdź G54':'Odtwórz XYZ';
  const passes=first===last?`Przejazd ${first}`:`Przejazdy ${first}–${last}`;
  const title=marking?'Potwierdzasz postój przed resetem?':
    verifying?'Sprawdzić zapisane G54?':'Odtworzyć pozycję po resecie?';
  const note=marking?'RPi zapisze potwierdzenie. Sterownik pozostanie bez zmian.':
    verifying?'Panel tylko odczyta pozycję i G54. Nie powtórzy zapisu.':
    `Panel przypisze obecnej pozycji X0 Y0 Z${position[2].toFixed(3)} mm w G54. Osie i wrzeciono pozostaną zatrzymane.`;
  return {
    action:marking?'project_sd_mark_park':'project_sd_restore_park',
    payload:{confirmed:true,cycle_id:sd.id,mode,file,nextFile,mapId,witnessId},
    title,label,
    description:`${passes} · ${file}\n\n${note} Przejazd ${next} wymaga osobnego startu. Jeśli nie możesz potwierdzić położenia, anuluj.`,
    checks:{
      fileComplete:'Cały wskazany plik został wykonany. Osie i wrzeciono stoją.',
      xyVerified:'Potwierdzam fizyczne X0 Y0 na PCB. Płytka, frez i osie pozostały na miejscu.',
      gapVerified:'Sprawdziłem niezależnie, że końcówka frezu jest 2 mm nad miedzią w X0 Y0.',
    },
    valid(cnc) {
      const current=cnc.project_sd?.parkRecovery;
      return cnc.project_sd?.active&&cnc.project_sd.id===sd.id&&current?.mode===mode&&
        current.file===file&&current.nextFile===nextFile&&current.mapId===mapId&&current.witnessId===witnessId&&
        (marking?!cnc.connected:cnc.connected&&cnc.fresh&&cnc.transport==='wifi'&&cnc.state==='Idle'&&cnc.probe_triggered===false);
    },
  };
}

export function parkHint(sd) {
  return ({
    mark:'Tylko po zakończeniu pliku i powrocie do X0 Y0 możesz zapisać postój przed resetem.',
    marked:'Postój zapisany. RPi czeka na powrót Wi-Fi. Nie ruszaj osi, płytki ani frezu.',
    pending:'Trwa przywracanie Wi-Fi. Nie resetuj sterownika. Po połączeniu sprawdź G54.',
    restore:'Po resecie sprawdź fizycznie X0 Y0 i prześwit 2 mm. Odtworzenie XYZ nie uruchamia frezowania.',
    verify:'Zapis G54 wymaga sprawdzenia. Pozostaw osie w miejscu.',
  })[sd?.parkRecovery?.mode];
}
