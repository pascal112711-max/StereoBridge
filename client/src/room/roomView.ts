// The control panel's live room: connected devices stand at the position of their channel; drag one to
// another position to change its channel, tap it to swap left/right, locate or test it.
//
// Like the drawing code in iso.ts this is the room view of the single-file page (v4.2.0), kept as it was:
// it builds and updates its own DOM (leader lines are measured, chips are dragged with pointer capture),
// so React only hands it a container and the service's state.
//
// New since then is the camera (camera.ts): on a wide stage a tap on a position flies the view to it.  A
// device's panel is then shown on the screen of its model; an empty position's card docks beside the scene.
import { onLang, tr } from '../i18n';
import { ASSIGNABLE, channelsFor, isPair, roleCode, roleDesc, roleLabel } from '../engine/roles';
import { fxBurst, levelOf, send, toast } from '../engine/engine';
import type { CtlState, DeviceInfo } from '../engine/store';
import { TOUR, mountCamera, type Anchor } from './camera';
import { SLOTS, isoLeads, isoMark, isoMount, isoSetModel, type IsoStage } from './iso';

const TEMPLATE =
  '<div class="room-head"><div>' +
    '<div class="card-title"><svg class="ico" aria-hidden="true"><use href="#i-sliders"/></svg><h2 id="roomTitle"></h2></div>' +
    '<p class="room-hint" id="roomHint"></p>' +
  '</div><span id="roomCount" class="room-count" aria-live="polite"></span></div>' +
  '<div id="stage" class="stage"></div>' +
  '<div id="devPop" class="dev-pop" hidden role="dialog" aria-labelledby="popName">' +
    '<div class="pop-head"><svg class="dev-ico" aria-hidden="true"><use id="popIco" href="#i-phone"/></svg><b id="popName"></b>' +
      '<button type="button" class="pop-close" id="popClose">×</button></div>' +
    '<div class="pop-sub" id="popSub"></div>' +
    '<div class="pop-label" id="popRoleLabel"></div>' +
    '<div class="pop-roles" id="popRoles"></div>' +
    '<label class="pop-swap" id="popSwapRow"><input type="checkbox" class="toggle" id="popSwap"> <span id="popSwapText"></span></label>' +
    '<div class="pop-acts">' +
      '<button type="button" id="popIdentify"><svg class="ico" aria-hidden="true"><use href="#i-locate"/></svg><span id="popIdentifyText"></span></button>' +
      '<button type="button" id="popTest"><svg class="ico" aria-hidden="true"><use href="#i-wave"/></svg><span id="popTestText"></span></button>' +
    '</div>' +
    '<div class="pop-stat" id="popStat"></div>' +
  '</div>' +
  // the camera on a position nobody stands at: what it is for, and whether the PC is sending it anything
  '<div id="posCard" class="dev-pop pos-card" hidden role="dialog" aria-labelledby="posName">' +
    '<div class="pop-head"><span class="pos-code" id="posCode"></span><b id="posName"></b>' +
      '<button type="button" class="pop-close" id="posClose">×</button></div>' +
    '<div class="pop-sub" id="posSub"></div>' +
    '<p class="pos-hint" id="posHint"></p>' +
    '<div class="pop-label" id="posLvLabel"></div>' +
    '<div class="pos-lv" aria-hidden="true"><i id="posLv"></i></div>' +
  '</div>';

interface SlotEl { root: HTMLElement; devs: HTMLElement; name: HTMLElement; empty: HTMLElement; sig?: string }
interface Drag { chip: HTMLElement; id: number; x: number; y: number; active: boolean; ghost: HTMLElement | null; over: HTMLElement | null; pid: number }
export interface RoomView {
  slotEls: Record<string, SlotEl>;
  render(ctl: CtlState | null): void;
  destroy(): void;
}

function setText(el: Element, t: string): void { if(el.textContent !== t) el.textContent = t; }
function kindOf(d: DeviceInfo): 'phone' | 'tablet' | 'desktop' {
  if(d.kind === 'phone' || d.kind === 'tablet' || d.kind === 'desktop') return d.kind;
  const l = d.label || '';
  return /iPad|Pad|Tab/i.test(l) ? 'tablet' : /Windows|Mac/.test(l) ? 'desktop' : 'phone';
}
// an iPhone (Safari reports "iPhone"; the iOS app its own name), else an Android phone
function isIos(d: DeviceInfo): boolean { return /iPhone|iPad|iPod|iOS/i.test(d.label || ''); }
const KIND_ICON = {phone: '#d-phone', tablet: '#d-tablet', desktop: '#d-laptop'};
function kindName(k: string): string { return ({phone: tr('手机', 'phone'), tablet: tr('平板', 'tablet'), desktop: tr('电脑', 'computer')} as Record<string, string>)[k] || ''; }
// old pages report no status code, only the Chinese label
function isLive(d: DeviceInfo): boolean { return d.code === 'playing' || d.state === '播放中'; }   // i18n-ok: protocol value

/** The words drawn inside a scene (the sofa's "YOU", the TV's caption). */
export function labelScene(st: IsoStage): void {
  st.scene.querySelectorAll('.you-txt').forEach(t => setText(t, tr('你', 'YOU')));
  st.scene.querySelectorAll('.tv-txt').forEach(t => setText(t, tr('电脑 · 屏幕', 'PC · SCREEN')));
}

export function mountRoom(root: HTMLElement): RoomView {
  root.innerHTML = TEMPLATE;
  const $ = <T extends Element = HTMLElement>(id: string): T => root.querySelector<T>('#' + id)!;
  const stage = $('stage'), pop = $('devPop'), card = $('posCard'), popSwap = $<HTMLInputElement>('popSwap');
  const slotEls: Record<string, SlotEl> = {}, roomChips = new Map<number, HTMLElement>(), pendingMove = new Map<number, {role: string; at: number}>();
  // popId: the device whose panel is open.  at: the position the camera is on (wide stages only); the panel
  // docked beside it is that device's, or the position's own card while nobody stands there.
  let drag: Drag | null = null, suppressClick = false, popId: number | null = null, at: string | null = null;
  let ctl: CtlState | null = null;

  for(const sl of SLOTS){
    const el = document.createElement('div');
    el.className = 'slot' + (sl.opt ? ' opt' : '');
    el.dataset.role = sl.role;
    el.innerHTML = '<div class="slot-tag"><b></b><span></span></div><div class="slot-devs"></div><div class="slot-empty"><span></span></div>';
    el.querySelector('b')!.textContent = roleCode(sl.role);
    el.addEventListener('click', (e) => { if(!suppressClick && !(e.target as Element).closest('.dev')) tap(sl.role); });
    stage.appendChild(el);
    slotEls[sl.role] = {root: el, devs: el.querySelector<HTMLElement>('.slot-devs')!, name: el.querySelector<HTMLElement>('.slot-tag span')!,
                        empty: el.querySelector<HTMLElement>('.slot-empty span')!};
  }
  const roomStage: IsoStage = isoMount(stage, (role) => slotEls[role].root);
  const cam = mountCamera(roomStage, {
    vars: root,
    step,
    home: closePop,
    relayout: () => { if(at !== null) renderPop(true, true); },
    busy: fxBurst,
  });
  roomStage.scene.addEventListener('click', (e) => {
    if(suppressClick) return;
    const g = (e.target as Element).closest<SVGGElement>('.spk');
    if(g) tap(g.dataset.role!);
  });
  if(document.fonts && document.fonts.ready) document.fonts.ready.then(() => { isoLeads(roomStage); });
  const roles = $('popRoles');
  for(const r of ASSIGNABLE){
    const b = document.createElement('button');
    b.type = 'button'; b.dataset.role = r; b.textContent = roleCode(r);
    b.addEventListener('click', () => { if(popId !== null) assignRole(popId, r); });
    roles.appendChild(b);
  }
  $('popClose').addEventListener('click', closePop);
  $('posClose').addEventListener('click', closePop);
  popSwap.addEventListener('change', () => {
    if(popId === null) return;
    send({type: 'device', id: popId, swap: popSwap.checked});
  });
  $('popIdentify').addEventListener('click', () => {
    const d = findDev(popId); if(!d) return;
    send({type: 'device', id: popId, identify: true});
    toast(tr(`正在定位 ${d.label || '设备'}：它会闪屏并“嘀”三声`, `Locating ${d.label || 'the device'}: it flashes and beeps three times`));
  });
  $('popTest').addEventListener('click', () => {
    const d = findDev(popId); if(!d) return;
    channelsFor(d.role).forEach((c, i) => setTimeout(() => send({type: 'test', role: c}), i * 1200));
  });
  const onDocDown = (e: PointerEvent): void => {
    if(popId === null && at === null) return;
    const t = e.target as Element;
    if(t.closest && (t.closest('#devPop') || t.closest('.dev') || t.closest('#stage .spk'))) return;
    // with the camera on a position, only a tap on the room itself (not on its panel or controls) leaves it
    if(at !== null && (!root.contains(t) || (t.closest && t.closest('#posCard, .cam-hud, #stage .slot')))) return;
    closePop();
  };
  const onDocKey = (e: KeyboardEvent): void => {
    if(e.key === 'Escape' && (popId !== null || at !== null)){
      const c = popId !== null ? roomChips.get(popId) : null;
      closePop();
      if(c) c.focus();
    }else if(at !== null && (e.key === 'ArrowLeft' || e.key === 'ArrowRight') && !e.altKey && !e.ctrlKey && !e.metaKey){
      const t = e.target as Element;
      if(t && t.closest && t.closest('input, select, textarea, [contenteditable]')) return;     // a slider or a field wants the key
      e.preventDefault();
      step(e.key === 'ArrowRight' ? 1 : -1);
    }
  };
  document.addEventListener('pointerdown', onDocDown);
  document.addEventListener('keydown', onDocKey);

  function labelRoom(): void {
    setText($('roomTitle'), tr('房间布局', 'Room layout'));
    setText($('roomHint'), tr('已连接的设备会按声道自动出现在对应位置。把设备拖到另一个位置即可更换声道；点一下设备可以交换左右、定位或测试。',
                             'Connected devices appear at the position of their channel automatically. Drag a device to another position to change its channel; tap a device to swap left/right, locate it or test it.'));
    for(const sl of SLOTS){
      const s = slotEls[sl.role];
      setText(s.name, roleLabel(sl.role).replace(/ [A-Z]+$/, ''));
      setText(s.empty, sl.opt ? tr('可选 · 拖设备到这里', 'optional · drop a device here') : tr('空位 · 拖设备到这里', 'empty · drop a device here'));
    }
    labelScene(roomStage);
    setText($('popRoleLabel'), tr('声道 / 角色', 'Channel / role'));
    setText($('popSwapText'), tr('交换左右', 'Swap left / right'));
    setText($('popIdentifyText'), tr('定位设备', 'Locate'));
    setText($('popTestText'), tr('测试', 'Test'));
    $('popClose').setAttribute('aria-label', tr('关闭', 'Close'));
    $('posClose').setAttribute('aria-label', tr('关闭', 'Close'));
    setText($('posLvLabel'), tr('电脑送到这里的信号', 'Signal the PC sends here'));
    cam.label();
    renderRoom();
    isoLeads(roomStage);
  }
  function findDev(id: number | null): DeviceInfo | undefined { return ((ctl && ctl.devices) || []).find(d => d.id === id); }
  function assignRole(id: number, role: string): void {
    const d = findDev(id);
    if(!d || d.role === role) return;
    send({type: 'device', id, role});
    pendingMove.set(id, {role, at: Date.now()});
    toast(tr(`已让 ${d.label || '设备'} 切换到 ${roleLabel(role)}`, `Switching ${d.label || 'the device'} to ${roleLabel(role)}`));
    renderRoom();
  }
  function makeChip(d: DeviceInfo): HTMLElement {
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'dev enter'; b.dataset.id = String(d.id);
    b.innerHTML = '<span class="dev-wave" aria-hidden="true"><i></i><i></i></span><svg class="dev-ico" aria-hidden="true"><use href="#i-phone"/></svg>' +
                  '<span class="dev-txt"><b></b><small></small></span><i class="ddot"></i><span class="dev-lv" aria-hidden="true"></span>';
    b.addEventListener('animationend', (e) => { if(e.animationName === 'cyIn') b.classList.remove('enter'); });
    b.addEventListener('pointerdown', onChipDown);
    b.addEventListener('pointermove', onChipMove);
    b.addEventListener('pointerup', onChipUp);
    b.addEventListener('pointercancel', onChipCancel);
    b.addEventListener('click', () => { if(suppressClick) return; if(popId === Number(b.dataset.id)) closePop(); else openPop(Number(b.dataset.id)); });
    return b;
  }
  function updateChip(b: HTMLElement, d: DeviceInfo): void {
    const k = kindOf(d);
    const use = b.querySelector('use')!;
    if(use.getAttribute('href') !== KIND_ICON[k]) use.setAttribute('href', KIND_ICON[k]);
    setText(b.querySelector('b')!, d.label || tr('设备', 'Device'));
    const extra = isPair(d.role) && d.swap ? tr(' · 已交换左右', ' · L/R swapped') : '';
    setText(b.querySelector('small')!, d.ip + ' · ' + kindName(k) + extra);
    const live = isLive(d);
    b.classList.toggle('live', live);
    const dot = 'ddot ' + (live ? 'ok' : 'warn');
    if(b.querySelector('.ddot')!.className !== dot) b.querySelector('.ddot')!.className = dot;
    b.style.setProperty('--lv', levelOf(d.role).toFixed(3));
    b.setAttribute('aria-label', `${d.label || tr('设备', 'Device')}, ${roleLabel(d.role)}, ${live ? tr('播放中', 'playing') : (d.state || '')}`);
  }
  function clearRoom(): void {
    for(const c of roomChips.values()) c.remove();
    roomChips.clear(); pendingMove.clear(); closePop();
    for(const r in slotEls){
      slotEls[r].root.classList.remove('filled');
      isoSetModel(roomStage, r, null); roomStage.spk[r].classList.remove('on', 'live'); roomStage.spk[r].classList.add('empty');
    }
    setText($('roomCount'), '');
  }
  function renderRoom(): void {
    if(!ctl) return;
    const devs = ctl.devices || [], seen = new Set<number>(), now = Date.now();
    let reframe = false;                    // the model in view is another one now: the camera frames it again
    for(const d of devs){
      seen.add(d.id);
      let chip = roomChips.get(d.id);
      if(!chip){ chip = makeChip(d); roomChips.set(d.id, chip); }
      updateChip(chip, d);
      let role = d.role;
      const pend = pendingMove.get(d.id);
      if(pend){ if(now - pend.at > 8000 || d.role === pend.role) pendingMove.delete(d.id); else role = pend.role; }
      chip.classList.toggle('pending', pendingMove.has(d.id));
      const host = slotEls[role] && slotEls[role].devs;
      if(host && chip.parentNode !== host && !(drag && drag.chip === chip)) host.appendChild(chip);
    }
    for(const [id, chip] of roomChips){
      if(seen.has(id)) continue;
      chip.remove(); roomChips.delete(id); pendingMove.delete(id);
      // Its panel was open.  With the camera on that position the view stays there: a device that was given
      // another channel joins again under a new id and is picked up below, and a position left empty shows its card.
      if(popId === id){ if(at !== null){ popId = null; reframe = true; }else closePop(); }
    }
    let moved = false;
    for(const r in slotEls){
      const s = slotEls[r], filled = s.devs.children.length > 0, lv = filled ? levelOf(r).toFixed(3) : '0';
      s.root.classList.toggle('filled', filled);
      s.root.style.setProperty('--lv', lv);
      // the model at this position follows the first device there (phone / tablet / laptop), else an empty speaker
      const first = filled ? findDev(Number((s.devs.firstElementChild as HTMLElement).dataset.id)) : null;
      if(isoSetModel(roomStage, r, first ? kindOf(first) : null, !!first && isIos(first))){ moved = true; if(first) cam.burst(r); if(r === at) reframe = true; }
      const live = filled && [...s.devs.children].some(c => c.classList.contains('live')), g = roomStage.spk[r];
      g.classList.toggle('empty', !filled); g.classList.toggle('on', filled); g.classList.toggle('live', live);
      g.style.setProperty('--lv', lv);
      isoMark(roomStage, r, live, !filled, Number(lv));
      const sig = s.devs.children.length + ':' + s.root.offsetHeight;
      if(s.sig !== sig){ s.sig = sig; moved = true; }
    }
    if(moved) isoLeads(roomStage);
    const n = devs.length;
    setText($('roomCount'), tr(`${n} 台设备在线`, `${n} DEVICE${n === 1 ? '' : 'S'} ONLINE`));
    if(popId !== null || at !== null) renderPop(reframe);
  }
  function firstAt(role: string): number | null {
    const c = slotEls[role].devs.firstElementChild as HTMLElement | null;
    return c ? Number(c.dataset.id) : null;
  }
  function placeOf(d: DeviceInfo): string { const pend = pendingMove.get(d.id); return pend ? pend.role : d.role; }
  // A position was tapped (its model, the "+" above it, or its name tag).
  function tap(role: string): void {
    if(!cam.enabled()){ const id = firstAt(role); if(id !== null) openPop(id); return; }
    if(at === role) closePop(); else visit(role, firstAt(role));
  }
  // Send the camera to a position; the panel comes in again as it arrives.
  function visit(role: string, id: number | null): void {
    at = role; popId = id;
    pop.hidden = card.hidden = true;
    void root.offsetWidth;
    renderPop(true);
  }
  function step(dir: 1 | -1): void {
    if(at === null) return;
    const role = TOUR[(TOUR.indexOf(at) + dir + TOUR.length) % TOUR.length];
    visit(role, firstAt(role));
  }
  function openPop(id: number): void {
    const d = findDev(id), role = d ? placeOf(d) : '';
    if(cam.enabled() && slotEls[role]) visit(role, id);
    else{ at = null; popId = id; renderPop(true); }
  }
  function closePop(): void { popId = null; at = null; pop.hidden = card.hidden = true; cam.focus(null); }
  // Beside the scene, at the right: the camera keeps the position clear of it and draws the callout to it.
  function dock(el: HTMLElement): Anchor {
    const rr = root.getBoundingClientRect(), sr = stage.getBoundingClientRect();
    const left = sr.right - 14 - el.offsetWidth, top = sr.top + Math.max(10, (sr.height - el.offsetHeight) / 2);
    el.classList.add('docked');
    el.style.left = (left - rr.left - root.clientLeft) + 'px'; el.style.top = (top - rr.top - root.clientTop) + 'px';
    return {x: left - sr.left, y: top - sr.top + 36};
  }
  function renderCard(role: string): void {
    const opt = SLOTS.some(sl => sl.role === role && sl.opt);
    setText($('posCode'), roleCode(role));
    setText($('posName'), roleLabel(role).replace(/ [A-Z]+$/, ''));
    setText($('posSub'), (opt ? tr('可选位置', 'Optional position') : tr('空位', 'Empty position')) + ' · ' + tr('等待设备', 'waiting for a device'));
    setText($('posHint'), roleDesc(role) + tr('在那台设备的页面上选这个位置即可；已经连上的设备，可以回到全景后拖到这里。',
                                              ' Pick this position on that device\'s page; a device that is already connected can be dragged here from the whole-room view.'));
    $('posLv').style.transform = `scaleX(${levelOf(role).toFixed(3)})`;
  }
  function renderPop(place: boolean, cut = false): void {
    if(popId === null){
      if(at === null) return;
      const id = firstAt(at);
      if(id !== null){ popId = id; renderPop(true, cut); return; }      // a device has arrived at the position in view
      renderCard(at);
      pop.hidden = true; card.hidden = false;
      if(place) cam.focus(at, {dock: () => dock(card)}, cut);
      return;
    }
    const d = findDev(popId);
    if(!d){ closePop(); return; }
    if(at !== null && placeOf(d) !== at){                               // it was given another channel: the camera goes with it
      if(!slotEls[placeOf(d)]){ closePop(); return; }
      at = placeOf(d); place = true;
    }
    const k = kindOf(d);
    card.hidden = true;
    pop.hidden = false;
    $<SVGUseElement>('popIco').setAttribute('href', KIND_ICON[k]);
    setText($('popName'), d.label || tr('设备', 'Device'));
    setText($('popSub'), `${d.ip} · ${kindName(k)} · ${roleLabel(d.role)} · ${isLive(d) ? tr('播放中', 'playing') : (d.state || '—')}`);
    const pend = pendingMove.get(d.id), current = pend ? pend.role : d.role;
    for(const b of $('popRoles').children) b.setAttribute('aria-pressed', String((b as HTMLElement).dataset.role === current));
    $('popSwapRow').hidden = !isPair(d.role);
    if(document.activeElement !== popSwap) popSwap.checked = !!d.swap;
    const ms = (v: number | null | undefined): string => v == null ? '—' : Math.round(v) + ' ms';
    const g = d.diag || {}, khz = g.sr ? (Number(g.sr) / 1000).toFixed(1) + ' kHz' : '—';
    const zh = `往返 ${ms(d.rtt)} · 余量 ${ms(d.ahead)} · 输出 ${ms(d.latency)} · 卡顿 ${d.glitches}\n` +                                   // i18n-ok: the Chinese half of tr() below
               `输出缓冲 ${g.buf || '—'} · ${khz} · 本机断音 ${g.under ?? '—'} · 喇叭上限 ${g.ceil ? g.ceil + '%' : '—'} · ${g.mode === 'playback' ? '稳定播放' : '低延迟'} · 页面 ${g.ver || '旧版'}`;   // i18n-ok
    const en = `RTT ${ms(d.rtt)} · buffer ${ms(d.ahead)} · output ${ms(d.latency)} · dropouts ${d.glitches}\n` +
               `output buffer ${g.buf || '—'} · ${khz} · local underruns ${g.under ?? '—'} · speaker max ${g.ceil ? g.ceil + '%' : '—'} · ${g.mode || '—'} · page ${g.ver || 'old'}`;
    setText($('popStat'), tr(zh, en));
    if(!place) return;
    // with the camera: on the screen of the device itself, or beside the scene when that screen comes out too small
    if(at !== null){ cam.focus(at, {panel: pop, dock: () => dock(pop)}, cut); return; }
    pop.classList.remove('docked');
    const chip = roomChips.get(d.id);
    if(!chip) return;
    const rr = root.getBoundingClientRect(), cr = chip.getBoundingClientRect();
    const w = pop.offsetWidth, h = pop.offsetHeight;
    let left = cr.left - rr.left + cr.width / 2 - w / 2;
    left = Math.max(12, Math.min(rr.width - w - 12, left));
    let top = cr.bottom - rr.top + 10;
    if(top + h > rr.height - 8) top = Math.max(8, cr.top - rr.top - h - 10);
    pop.style.left = left + 'px'; pop.style.top = top + 'px';
  }
  // Drag and drop with pointer events: the same code for mouse, pen and touch.
  function onChipDown(e: PointerEvent): void {
    if(e.button !== 0) return;
    const chip = e.currentTarget as HTMLElement;
    drag = {chip, id: Number(chip.dataset.id), x: e.clientX, y: e.clientY, active: false, ghost: null, over: null, pid: e.pointerId};
    try{ chip.setPointerCapture(e.pointerId); }catch{ /* pointer already gone */ }
  }
  function onChipMove(e: PointerEvent): void {
    if(!drag || drag.chip !== e.currentTarget) return;
    if(!drag.active){
      if(Math.hypot(e.clientX - drag.x, e.clientY - drag.y) < 7) return;
      drag.active = true; closePop();
      const g = drag.chip.cloneNode(true) as HTMLElement;
      g.classList.remove('enter', 'pending'); g.classList.add('dev-ghost'); g.removeAttribute('data-id');
      document.body.appendChild(g); drag.ghost = g;
      drag.chip.classList.add('dragging'); stage.classList.add('dragmode');
    }
    e.preventDefault();
    drag.ghost!.style.left = e.clientX + 'px'; drag.ghost!.style.top = e.clientY + 'px';
    const el = document.elementFromPoint(e.clientX, e.clientY);
    const hit = el && el.closest ? el.closest<HTMLElement | SVGGElement>('#stage .slot, #stage .spk') : null;
    const slot = hit ? slotEls[hit.dataset.role!].root : null;
    if(drag.over !== slot){
      if(drag.over){ drag.over.classList.remove('over'); roomStage.spk[drag.over.dataset.role!].classList.remove('over'); }
      drag.over = slot;
      if(slot){ slot.classList.add('over'); roomStage.spk[slot.dataset.role!].classList.add('over'); }
    }
  }
  function endDrag(apply: boolean): void {
    const d = drag; drag = null;
    if(!d || !d.active) return;
    suppressClick = true; setTimeout(() => { suppressClick = false; }, 0);
    if(d.ghost) d.ghost.remove();
    d.chip.classList.remove('dragging'); stage.classList.remove('dragmode');
    if(d.over){
      d.over.classList.remove('over'); roomStage.spk[d.over.dataset.role!].classList.remove('over');
      if(apply) assignRole(d.id, d.over.dataset.role!);
    }
  }
  function onChipUp(e: PointerEvent): void { if(drag && drag.chip === e.currentTarget) endDrag(true); }
  function onChipCancel(e: PointerEvent): void { if(drag && drag.chip === e.currentTarget) endDrag(false); }

  const offLang = onLang(labelRoom);
  labelRoom();
  clearRoom();

  return {
    slotEls,
    render(next: CtlState | null): void {
      const had = !!ctl;
      ctl = next;
      if(ctl) renderRoom();
      else if(had) clearRoom();
    },
    destroy(): void {
      offLang();
      document.removeEventListener('pointerdown', onDocDown);
      document.removeEventListener('keydown', onDocKey);
      if(drag && drag.ghost) drag.ghost.remove();
      cam.destroy();
      roomStage.destroy();
      root.textContent = '';
    },
  };
}
