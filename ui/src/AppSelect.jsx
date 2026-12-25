import {useEffect,useLayoutEffect,useRef,useState} from 'preact/hooks';
import {IconCheck,IconChevronDown} from '@tabler/icons-preact';
import './retention-select.css';

export function AppSelect({id,label,labelledBy,value,options,onChange,
  disabled=false,placeholder='Wybierz…',confirmSelection=false}) {
  const root=useRef(),trigger=useRef(),menu=useRef();
  const [open,setOpen]=useState(false),[active,setActive]=useState(0);
  const [position,setPosition]=useState({});
  const selected=options.findIndex(option=>String(option.value)===String(value));
  const labelId=labelledBy||`${id}-label`;
  const unavailable=disabled||options.length===0;

  function show(index=Math.max(0,selected)) {
    if(unavailable)return;
    const field=trigger.current;
    const rect=field.getBoundingClientRect();
    const view=window.visualViewport;
    const viewTop=view?.offsetTop??0;
    const shell=field.closest('.mobile-panel');
    const edge=Math.max(viewTop,shell?.querySelector('.topbar')?.getBoundingClientRect().bottom??0);
    const navTop=!field.closest('dialog[open]')&&shell?.querySelector('.workspace > .tabs')?.getBoundingClientRect().top;
    const bottom=Math.min(viewTop+(view?.height??innerHeight),navTop||innerHeight);
    const above=rect.top-edge-12,below=bottom-rect.bottom-12;
    const height=Math.min(320,options.length*44+10);
    const dropDown=below>=height||below>=above;
    const width=Math.min(Math.max(160,rect.width),(view?.width??innerWidth)-24);
    setPosition({width,left:Math.max(12,Math.min(rect.left,(view?.width??innerWidth)-width-12)),
      ...(dropDown?{top:rect.bottom+4}:{bottom:innerHeight-rect.top+4}),
      maxHeight:Math.max(0,Math.min(height,dropDown?below:above))});
    setActive(index);
    setOpen(true);
  }

  function choose(index) {
    const option=options[index];
    if(!option||unavailable)return;
    setOpen(false);
    trigger.current.focus({preventScroll:true});
    if(index!==selected||confirmSelection)onChange(option.value);
  }

  function keyDown(event) {
    if(unavailable)return;
    const {key}=event;
    if(key==='Tab'){setOpen(false);return;}
    if(key==='Escape'&&open){event.preventDefault();event.stopPropagation();setOpen(false);return;}
    if(!['ArrowDown','ArrowUp','Home','End','Enter',' '].includes(key))return;
    event.preventDefault();
    if(key==='Enter'||key===' '){if(open)choose(active);else show();return;}
    const index=key==='Home'?0:key==='End'?options.length-1:
      (active+(key==='ArrowDown'?1:-1)+options.length)%options.length;
    if(open)setActive(index);
    else show(key==='Home'||key==='End'?index:Math.max(0,selected));
  }

  useLayoutEffect(()=>{
    if(!open||!menu.current)return;
    const panel=menu.current;
    panel.showPopover();
    return ()=>panel.hidePopover();
  },[open]);
  useLayoutEffect(()=>{
    if(!open||!menu.current)return;
    const panel=menu.current,option=panel.children[active];
    if(!option)return;
    const bounds=panel.getBoundingClientRect(),row=option.getBoundingClientRect();
    if(row.top<bounds.top)panel.scrollTop+=row.top-bounds.top;
    else if(row.bottom>bounds.bottom)panel.scrollTop+=row.bottom-bounds.bottom;
  },[open,active]);
  useEffect(()=>{if(unavailable)setOpen(false);},[unavailable]);
  useEffect(()=>{
    if(!open)return;
    const outside=event=>{if(!root.current?.contains(event.target))setOpen(false);};
    // Background panels can scroll when a status report arrives. Only a
    // change in this control's position should dismiss its anchored list.
    const anchor=trigger.current.getBoundingClientRect();
    const viewport=window.visualViewport;
    const width=viewport?.width??innerWidth,height=viewport?.height??innerHeight;
    const close=()=>{
      const rect=trigger.current?.getBoundingClientRect();
      if(!rect||Math.abs(rect.top-anchor.top)>1||Math.abs(rect.left-anchor.left)>1||
          Math.abs((viewport?.width??innerWidth)-width)>1||Math.abs((viewport?.height??innerHeight)-height)>1)setOpen(false);
    };
    const scroll=event=>{if(!menu.current?.contains(event.target))close();};
    document.addEventListener('pointerdown',outside);
    window.addEventListener('scroll',scroll,true);
    window.addEventListener('resize',close);
    window.visualViewport?.addEventListener('resize',close);
    return ()=>{
      document.removeEventListener('pointerdown',outside);
      window.removeEventListener('scroll',scroll,true);
      window.removeEventListener('resize',close);
      window.visualViewport?.removeEventListener('resize',close);
    };
  },[open]);

  const caption=label&&<label id={labelId} for={id}>{label}</label>;
  if(typeof HTMLElement.prototype.showPopover!=='function')return <div class="retention-choice app-select">
    {caption}
    <select id={id} aria-labelledby={labelId} value={selected<0?'':String(value)} disabled={unavailable}
      onChange={event=>onChange(options[event.currentTarget.selectedIndex-(selected<0?1:0)].value)}>
      {selected<0&&<option value="" disabled>{placeholder}</option>}
      {options.map(option=><option key={option.value} value={option.value}>{option.label}</option>)}
    </select>
  </div>;
  return <div class="retention-choice app-select" ref={root}>
    {caption}
    <button ref={trigger} id={id} type="button" role="combobox"
      aria-labelledby={`${labelId} ${id}-value`} aria-haspopup="listbox" aria-expanded={open}
      aria-controls={open?`${id}-options`:undefined} aria-activedescendant={open?`${id}-option-${active}`:undefined}
      disabled={unavailable} onClick={()=>open?setOpen(false):show()} onKeyDown={keyDown}>
      <span id={`${id}-value`}>{selected<0?placeholder:options[selected].label}</span>
      <IconChevronDown size={17} class="select-chevron"/>
    </button>
    {open&&<div ref={menu} id={`${id}-options`} role="listbox" aria-labelledby={labelId}
      class="app-select-menu" popover="manual" style={position}>
      {options.map((option,index)=><div key={option.value} id={`${id}-option-${index}`}
        role="option" aria-selected={index===selected}
        class={`select-option${index===active?' active':''}`}
        onMouseDown={event=>event.preventDefault()} onClick={()=>choose(index)}>
        <span>{option.label}</span>{index===selected&&<IconCheck size={17} aria-hidden="true"/>}
      </div>)}
    </div>}
  </div>;
}
