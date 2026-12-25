import {render} from 'preact';
import {useEffect,useState} from 'preact/hooks';
import {IconArrowLeft,IconAdjustmentsHorizontal,IconCpu} from '@tabler/icons-preact';
import {ProfileHub} from '../src/PcbProfiles.jsx';
import {ProfileNavigation} from '../src/ProfileNavigation.jsx';
import {ProbeSettingsPanel} from '../src/ProbeSettingsPanel.jsx';
import {preview} from './store.js';
import '../src/service.css';
import '../src/style.css';
import '../src/compact.css';
import '../src/desktop.css';
import '../src/probe.css';
import '../src/mobile.css';
import '../src/profile-pages.css';
import './preview.css';

function Preview() {
  const [kind,pick]=useState('isolation'),[path,setPath]=useState([]),[dirty,setDirty]=useState(false);
  const [settings,showSettings]=useState(false);
  const cnc=preview.cnc.value,notice=preview.notice.value;
  const [mobile,setMobile]=useState(()=>matchMedia('(max-width:760px)').matches);
  useEffect(()=>{
    const size=matchMedia('(max-width:760px)');
    function resize(){
      if(!path.length&&!document.querySelector('.profile-workflow,.tool-editor'))setMobile(size.matches);
    }
    resize();
    size.addEventListener('change',resize);
    return ()=>size.removeEventListener('change',resize);
  },[path,kind,cnc]);
  const page=path.at(-1)??{id:kind,title:'Profile narzędzi'};
  useEffect(()=>{window.scrollTo(0,0);},[page.id,settings]);
  useEffect(()=>{
    if(notice){const handle=setTimeout(()=>{preview.notice.value='';},2800);return ()=>clearTimeout(handle);}
  },[notice]);
  function back(){
    if(settings){showSettings(false);return;}
    if(path.length===1&&dirty&&!confirm('Odrzucić niezapisane zmiany?'))return;
    setPath(items=>items.slice(0,-1));
  }
  const nav={screen:page,current:page,kind,back,setDirty,
    open:(id,title,data)=>setPath(items=>[...items,{id,title,...data}]),
    home:(depth=1)=>setPath(items=>items.slice(0,depth-1))};
  async function ask(action,data){
    if(!['profile_delete','process_profile_delete'].includes(action))return;
    if(!confirm('Usunąć ten profil z podglądu?'))return;
    if(data.execute)await data.execute();else await preview.send({action,...data});
  }
  return <main class={'compact profile-preview'+(mobile?' mobile-panel':'')}>
    <header class="preview-strip">
      <span><IconCpu size={23} stroke={1.7}/> TTC3018</span>
      <span class="preview-mode">Podgląd lokalny</span>
    </header>
    <div class="preview-workbench">
      <div class="preview-title">
        {(settings||path.length>0)&&<button type="button" aria-label="Wróć" onClick={back}><IconArrowLeft size={20}/></button>}
        <h1>{settings?'Ustawienia stanowiska':page.title}</h1>
        {!settings&&!path.length&&<button type="button" aria-label="Ustawienia stanowiska" title="Ustawienia stanowiska"
          class="preview-options" onClick={()=>showSettings(true)}><IconAdjustmentsHorizontal size={22}/></button>}
      </div>
      {settings?<ProbeSettingsPanel controller={preview} cnc={cnc}/>:
        <div class={mobile?'mobile-profile-content':'preview-desktop'}>
          <ProfileNavigation.Provider value={mobile?nav:null}>
            <ProfileHub controller={preview} cnc={cnc} ask={ask} kind={kind} onKindChange={pick}/>
          </ProfileNavigation.Provider>
        </div>}
      <footer>Przykładowe dane · Zapis tylko w tej przeglądarce · Bez połączenia z CNC</footer>
    </div>
    {notice&&<div class="preview-notice" role="status">{notice}</div>}
  </main>;
}
render(<Preview/>,document.getElementById('preview'));
