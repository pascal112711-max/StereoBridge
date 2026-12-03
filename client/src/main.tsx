import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import './styles/fonts.css';
import './styles/app.css';
import './room/room.css';
import './styles/lyrics.css';
import { App } from './App';
import { APP_VERSION } from './version';
import { IS_DESKTOP_APP } from './platform';
import { initTheme } from './theme';
import { debug, initEngine } from './engine/engine';
import { appStore } from './engine/store';

initTheme();
initEngine();

// Not an API: a handle for the end-to-end test and for looking at a device from its browser console.
window.__sb = {version: APP_VERSION, engine: debug, store: appStore, room: null};

// Rendered before this script returns, so the page is complete by the time `load` fires.
const root = createRoot(document.getElementById('root')!);
flushSync(() => root.render(<StrictMode><App /></StrictMode>));

if(IS_DESKTOP_APP) void import('./desktop').then(m => m.initDesktop());
