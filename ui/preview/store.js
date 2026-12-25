import {signal} from '@preact/signals';
import {firstPass} from '../src/profile-motion.js';
import {mechanicalMotionDefaults} from '../src/mechanical-motion.js';

const key='ttc3018.preview.profiles.v1';
const v=(id,name,tip,angle,rows)=>({id,name,depth:rows.at(-1).depth,
  conditions:{tip,angle,feed:rows.at(-1).feed,power:300,plunge:20},
  fingerprint:id,draft:true,cut_passes:rows,motion:{acceleration:5,junction_deviation:.005}});
const tool=(id,name,kind,values)=>({id,name,kind,fingerprint:id,values:{clearanceMm:3,...mechanicalMotionDefaults,...values}});
const drill=(id,name,diameter)=>tool(id,name,'drilling',{drillDiameterMm:diameter,drillOverrunMm:.2,drillFeed:20});
const endMill=(id,name,retention)=>tool(id,name,'outline',{outlineDepthMode:'remaining',retention,
  millDiameterMm:1,millFeed:40,millPlunge:20,stepDownMm:.2,remainingMm:.2,...(retention==='tabs'?{millOverrunMm:.2}:{})});
function samples(){
  const initial=v('v1','Izolacja standardowa',.1,30,[firstPass()]);
  return {selected:initial.id,station:{revision:1},profiles:[initial,
    v('v2','Dwa przejazdy',.1,30,[{...firstPass(),depth:.05,feed:60},{...firstPass(),depth:.1}]),
    v('v3','Drobne ścieżki',.05,20,[{...firstPass(),depth:.05,feed:30}])],
    tools:[drill('d1','Otwory według projektu',0),drill('d2','Elementy przewlekane',.8),
      endMill('m1','Obrys z mostkami','tabs'),endMill('m2','Cienka warstwa','skin')]};
}
let state;
try{state=JSON.parse(localStorage.getItem(key));}catch{}
state??=samples();
function view(){
  return {connected:false,info:[],probe_settings:state.station,calibration_profiles:{
    profiles:state.profiles,selected:state.profiles.find(p=>p.id===state.selected)}};
}
const cnc=signal(view()),notice=signal('');
function persist(message){
  cnc.value=view();
  try{localStorage.setItem(key,JSON.stringify(state));notice.value=message;}
  catch{notice.value='Zmiany są dostępne do zamknięcia strony.';}
}
function upsert(list,item) {
  const pos=list.findIndex(p=>p.id===item.id);
  if(pos<0)list.push(item);else list[pos]=item;
}
const uid=()=>crypto.randomUUID();
export const preview={
  known:signal(true),active:signal(false),pending:signal(false),manualReady:signal(false),connectReady:signal(true),
  cnc,notice,createdProfile:signal(null),profileError:signal(''),probeSettingsError:signal(''),info:m=>notice.value=m,
  async send(p){
    const old=state.profiles.find(item=>item.id===p.profile_id);
    if(p.action==='profile_select'&&old)state.selected=old.id;
    else if(p.action==='profile_create'||(p.action==='profile_update'&&p.source==='settings'&&old)){
      const item={...(p.action==='profile_create'?{id:uid(),draft:true}:old),name:p.name,depth:p.depth,
        conditions:{tip:p.tip,angle:p.angle,feed:p.feed,power:p.power,plunge:p.plunge},
        ...(p.cut_passes?{cut_passes:p.cut_passes}:{}),...(p.motion?{motion:p.motion}:{}),fingerprint:uid()};
      upsert(state.profiles,item);preview.createdProfile.value=item;
    }else if(p.action==='profile_delete'&&old){
      state.profiles=state.profiles.filter(item=>item!==old);
      state.selected=state.profiles[0]?.id;
    }else if(p.action==='probe_settings_save'){
      state.station={...p,revision:state.station.revision+1};
    }else return false;
    persist(p.action==='profile_select'?notice.value:'Zapisano w tej przeglądarce.');
    return true;
  },
  async profileApi(_,path,options={}){
    const p=options.body?JSON.parse(options.body):{};
    if(path==='/api/pcb-profiles/save'){
      upsert(state.tools,{id:p.id||uid(),kind:p.kind,name:p.name,values:p.values,fingerprint:uid()});
      persist('Zapisano w tej przeglądarce.');
    }else if(path==='/api/pcb-profiles/delete'){
      state.tools=state.tools.filter(item=>item.id!==p.id);persist('Usunięto profil.');
    }else if(path!=='/api/pcb-profiles')throw Error('Brak połączenia z maszyną.');
    return {json:async()=>({profiles:state.tools})};
  },
};
