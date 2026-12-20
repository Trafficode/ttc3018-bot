import {IconAlertCircleFilled,IconChevronRight} from '@tabler/icons-preact';

export function StageReadinessList({items,onSelect,expanded=false,hasDiagnostic=false}) {
  return <ul class="stage-readiness-list">{items.map(item=><li key={item.key}>
    {item.label&&item.target?<button type="button" class="stage-readiness-step" onClick={()=>onSelect(item)}>
      <IconAlertCircleFilled size={17} aria-hidden="true"/><span>{item.label}</span><IconChevronRight size={15} aria-hidden="true"/>
    </button>:item.label?<strong class="stage-readiness-step"><IconAlertCircleFilled size={17} aria-hidden="true"/>{item.label}</strong>:null}
    {(expanded||!item.target)&&item.reasons.map(reason=><p key={reason}>{reason}</p>)}
    {expanded&&hasDiagnostic&&item.blocksMeasurement&&<small>Dotyczy też pomiaru Z</small>}
  </li>)}</ul>;
}

export function StageReadiness({items,onSelect,onAll,hasDiagnostic}) {
  if(!items.length)return null;
  const count=items.filter(item=>item.label).length;
  const summary=count===0?'Oczekiwanie przed startem':
    count===1?'Do startu brakuje 1 kroku':`Do startu brakuje ${count} kroków`;
  const compact=!!onAll;
  const visible=compact?items.filter(item=>item.target).slice(0,items.length<=2?2:1):items;
  const details=compact&&(visible.length>0?items.length>visible.length:items.length>1||!!items[0].label);
  return <div id="project-execution-readiness" class="stage-readiness">
    <div class="stage-readiness-heading">
      <strong role="status">{summary}</strong>
      {details&&<button type="button" class="stage-readiness-more" aria-haspopup="dialog" onClick={onAll}>
        {visible.length?'Pokaż wszystkie':'Szczegóły'}<IconChevronRight size={15} aria-hidden="true"/>
      </button>}
    </div>
    {visible.length>0?<StageReadinessList items={visible} onSelect={onSelect} expanded={!compact} hasDiagnostic={hasDiagnostic}/>:
      <p class="stage-readiness-wait">{items[0].label||items[0].reasons[0]}</p>}
  </div>;
}
