import {createContext} from 'preact';
import {useContext,useEffect,useId,useLayoutEffect,useRef,useState} from 'preact/hooks';
import {IconChevronLeft,IconChevronRight,IconPlayerStop,IconX} from '@tabler/icons-preact';

const portrait = '(max-width: 760px) and (orientation: portrait)';
export const MobileStopContext=createContext(null);
export const MobileLayoutContext=createContext(false);

export function usePortraitPanel() {
  const [mobile,setMobile]=useState(()=>window.matchMedia(portrait).matches);
  useEffect(()=>{
    const query=window.matchMedia(portrait);
    const update=()=>setMobile(query.matches);
    query.addEventListener('change',update);
    update();
    return ()=>query.removeEventListener('change',update);
  },[]);
  return mobile;
}

export function useMobileViewport(shell, mobile) {
  useLayoutEffect(()=>{
    if(!mobile||!shell.current)return;
    const root=shell.current;
    const top=root.querySelector('.topbar');
    const viewport=window.visualViewport;
    const measureViewport=()=>{
      if(!viewport||viewport.scale!==1)return;
      const offset=Math.max(0,viewport.offsetTop);
      root.style.setProperty('--panel-viewport-top',`${offset}px`);
      root.style.setProperty('--panel-viewport-height',`${viewport.height}px`);
      root.style.setProperty('--panel-viewport-inset-bottom',`${Math.max(0,window.innerHeight-viewport.height-offset)}px`);
    };
    const measure=()=>{
      const topRect=top.getBoundingClientRect();
      if(topRect.height)root.style.setProperty('--panel-top',`${topRect.bottom-root.getBoundingClientRect().top}px`);
    };
    const observer=new ResizeObserver(measure);
    observer.observe(top);
    viewport?.addEventListener('resize',measureViewport);
    viewport?.addEventListener('scroll',measureViewport);
    measureViewport();
    measure();
    return ()=>{
      observer.disconnect();
      viewport?.removeEventListener('resize',measureViewport);
      viewport?.removeEventListener('scroll',measureViewport);
    };
  },[shell,mobile]);
}

export function MobileRow({label,value,icon:Icon,onClick,expanded,disabled,alert=false,opensDialog=true}) {
  return <button type="button" class={`mobile-row${alert?' mobile-row-alert':''}`} aria-haspopup={opensDialog?'dialog':undefined}
    aria-expanded={expanded} disabled={disabled} onClick={onClick}>
    {Icon&&<Icon size={20} aria-hidden="true"/>}
    {opensDialog?<><span class="mobile-row-label">{label}</span>
      {value!=null&&<span class="mobile-row-value">{value}</span>}</>:<span class="mobile-row-copy">
      <span class="mobile-row-label">{label}</span>{value!=null&&<span class="mobile-row-value">{value}</span>}
    </span>}
    <IconChevronRight size={17} aria-hidden="true"/>
  </button>;
}

export function MobilePages({open,children,pageKey,initialSelector,bodyClass='mobile-sheet-body',scrollable=false}) {
  const outer=useRef(null), windowRef=useRef(null), content=useRef(null);
  const [offsets,setOffsets]=useState([0]), [page,setPage]=useState(0);
  useLayoutEffect(()=>{
    if(!open||scrollable){setPage(0);return;}
    const body=content.current, frame=outer.current, area=windowRef.current;
    if(!body||!frame||!area)return;
    let initial=true;
    const measure=()=>{
      const height=body.offsetHeight;
      const capacity=frame.clientHeight;
      if(!height||!capacity)return;
      const navHeight=parseFloat(getComputedStyle(frame.querySelector('.mobile-page-nav')).minHeight);
      const pageHeight=Math.max(60,capacity-navHeight);
      const end=Math.max(0,height-pageHeight);
      const next=[0];
      if(height>capacity+1){
        const origin=body.getBoundingClientRect().top;
        const edges=Array.from(body.querySelectorAll('button, input, select, summary, p, li, label, figure, [data-mobile-block]'))
          .filter(node=>node.getClientRects().length&&getComputedStyle(node).position!=='fixed')
          .map(node=>Math.max(0,Math.floor(node.getBoundingClientRect().top-origin)-8))
          .sort((a,b)=>a-b);
        while(next.at(-1)<end){
          const from=next.at(-1);
          const limit=from+Math.max(30,pageHeight-20);
          const edge=edges.findLast(y=>y<=limit&&y>=from+pageHeight*.55);
          next.push(Math.min(end,edge??limit));
        }
      }
      setOffsets(previous=>previous.length===next.length&&previous.every((value,index)=>value===next[index])?previous:next);
      if(initial){
        const selected=initialSelector&&body.querySelector(initialSelector);
        const y=selected?selected.getBoundingClientRect().top-body.getBoundingClientRect().top:0;
        setPage(Math.max(0,next.findLastIndex(offset=>offset<=y)));
        initial=false;
      }else setPage(value=>Math.min(value,next.length-1));
      if(next.length===1&&area.scrollTop)area.scrollTop=0;
    };
    const observer=new ResizeObserver(measure);
    observer.observe(frame);
    observer.observe(body);
    measure();
    return ()=>observer.disconnect();
  },[open,pageKey,initialSelector,scrollable]);
  useLayoutEffect(()=>{
    if(!scrollable&&windowRef.current)windowRef.current.scrollTop=offsets[page]??0;
  },[offsets,page,open,scrollable]);
  useLayoutEffect(()=>{
    if(scrollable&&windowRef.current)windowRef.current.scrollTop=0;
  },[pageKey,scrollable]);
  function reveal(event){
    if(offsets.length===1)return;
    const target=event.target;
    if(target.closest('.mobile-paged-content')!==content.current)return;
    const body=windowRef.current, bounds=body.getBoundingClientRect(), item=target.getBoundingClientRect();
    if(item.top>=bounds.top&&item.bottom<=bounds.bottom)return;
    const y=item.top-content.current.getBoundingClientRect().top;
    const next=offsets.findLastIndex(offset=>offset<=y);
    setPage(Math.max(0,next));
  }
  return <div ref={outer} class="mobile-paged">
    <div ref={windowRef} class={scrollable?'mobile-page-window mobile-natural-scroll':'mobile-page-window'} onFocusIn={scrollable?undefined:reveal}>
      <div ref={content} class={`${bodyClass} mobile-paged-content`}>{children}</div>
    </div>
    {!scrollable&&<nav class="mobile-page-nav" aria-label="Strony panelu" hidden={offsets.length<2}>
      <button type="button" disabled={page===0} onClick={()=>setPage(page-1)} aria-label="Poprzednia strona"><IconChevronLeft size={18}/>Wstecz</button>
      <span role="status">{page+1} / {offsets.length}</span>
      <button type="button" disabled={page>=offsets.length-1} onClick={()=>setPage(page+1)} aria-label="Następna strona">Dalej<IconChevronRight size={18}/></button>
    </nav>}
  </div>;
}

export function MobileSheet({id,title,open,onClose,onBack,pageKey,initialSelector,scrollable=false,footer,children}) {
  const heading=useId(), headingRef=useRef(null), dialog=useRef(null), closeButton=useRef(null);
  const stop=useContext(MobileStopContext);
  useLayoutEffect(()=>{
    const element=dialog.current;
    if(!open)return;
    element.showModal();
    closeButton.current.focus({preventScroll:true});
    return ()=>{if(element.open)element.close();};
  },[open]);
  useLayoutEffect(()=>{
    if(!open||pageKey==null)return;
    const target=initialSelector&&dialog.current.querySelector(initialSelector);
    if(target&&scrollable)target.scrollIntoView({block:'nearest'});
    (target||headingRef.current)?.focus({preventScroll:true});
  },[open,pageKey,initialSelector,scrollable]);
  return <dialog id={id} ref={dialog} class="mobile-sheet" aria-labelledby={heading}
    onCancel={event=>{event.preventDefault();onClose();}}
    onClick={event=>{if(event.target===event.currentTarget)onClose();}}>
    <div class="mobile-sheet-frame">
      <header class="mobile-sheet-header">
        {onBack&&<button type="button" class="mobile-sheet-back" onClick={onBack}>
          <IconChevronLeft size={20} aria-hidden="true"/>Wróć
        </button>}
        <h2 id={heading} ref={headingRef} tabIndex={pageKey!=null?-1:undefined}>{title}</h2>
        {stop&&<button type="button" class="stop" aria-label={stop.label} disabled={stop.disabled} onClick={stop.run}>
          <IconPlayerStop size={18} aria-hidden="true"/>Stop
        </button>}
        <button ref={closeButton} type="button" aria-label="Zamknij" onClick={onClose}><IconX size={21}/></button>
      </header>
      {scrollable?<div class="mobile-sheet-body mobile-sheet-scroll" role="region" aria-label={title} tabIndex={0}>{children}</div>
        :<MobilePages open={open} pageKey={pageKey} initialSelector={initialSelector}>{children}</MobilePages>}
      {footer&&<footer class="mobile-sheet-footer">{footer}</footer>}
    </div>
  </dialog>;
}

export function MobileDisclosure({label,title=label,value,icon,alert,visible=true,children}) {
  const [open,setOpen]=useState(false);
  useEffect(()=>{if(!visible)setOpen(false);},[visible]);
  return <>
    <MobileRow label={label} value={value} icon={icon} alert={alert} expanded={open&&visible} onClick={()=>setOpen(true)}/>
    <MobileSheet title={title} open={open&&visible} onClose={()=>setOpen(false)}>{children}</MobileSheet>
  </>;
}
