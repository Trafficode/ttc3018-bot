import {signal} from '@preact/signals';

export const installPrompt = signal(null);
export const installed = signal(window.matchMedia('(display-mode: standalone)').matches);
window.addEventListener('beforeinstallprompt', event => {event.preventDefault();installPrompt.value=event;});
window.addEventListener('appinstalled', () => {installed.value=true;installPrompt.value=null;});

export async function reloadIfPanelUpdated() {
  const marker = 'meta[name="panel-release"]';
  const current = document.querySelector(marker)?.content;
  if (!current) return false;
  try {
    const response = await fetch('/', {cache:'no-store', signal:AbortSignal.timeout(3500)});
    if (!response.ok) return false;
    const page = new DOMParser().parseFromString(await response.text(), 'text/html');
    const latest = page.querySelector(marker)?.content;
    if (!latest || latest === current) return false;
  } catch {
    return false;
  }
  window.location.reload();
  return true;
}

export function attachAppLifecycle(controller) {
  // Returning to a suspended Android app requires fresh server evidence before
  // manual controls become available. Never restore a browser's old live state.
  const refresh = () => {controller.invalidateStatus('checking');controller.refresh(true);};
  window.addEventListener('offline', () => {controller.invalidateStatus('offline');});
  window.addEventListener('online', refresh);
  document.addEventListener('visibilitychange', () => {if(document.visibilityState==='visible')refresh();});
  if (window.isSecureContext && 'serviceWorker' in navigator) {
    navigator.serviceWorker.register('/sw.js',{updateViaCache:'none'}).catch(()=>{
      // The live panel remains usable if registration fails; no fake installed state.
    });
  }
}
