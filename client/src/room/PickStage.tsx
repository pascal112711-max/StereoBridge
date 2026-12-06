// The role map on the setup page: the same room, tap the position (or its name) this device stands at.
import { useLayoutEffect, useRef } from 'react';
import { useLang, tr } from '../i18n';
import { IS_IOS, deviceKind } from '../platform';
import { selectRole } from '../engine/engine';
import { roleCode, type Role } from '../engine/roles';
import { isoLeads, isoMark, isoMount, isoSetModel, type IsoStage } from './iso';
import { labelScene } from './roomView';

// in the order of the old page's markup (it is also the keyboard order)
const SPOTS: {role: Role; name: () => string}[] = [
  {role: 'FL', name: () => tr('前左', 'Front left')},
  {role: 'FR', name: () => tr('前右', 'Front right')},
  {role: 'FRONT', name: () => tr('前置立体声', 'Front stereo')},
  {role: 'FC', name: () => tr('前中（可选）', 'Centre (optional)')},
  {role: 'LFE', name: () => tr('低音炮（可选）', 'Subwoofer (optional)')},
  {role: 'SL', name: () => tr('后左', 'Rear left')},
  {role: 'SR', name: () => tr('后右', 'Rear right')},
  {role: 'REAR', name: () => tr('后置立体声', 'Rear stereo')},
];

export function PickStage({role, disabled}: {role: Role; disabled: boolean}) {
  const ref = useRef<HTMLDivElement>(null);
  const stage = useRef<IsoStage | null>(null);
  const lang = useLang();

  useLayoutEffect(() => {
    const el = ref.current!;
    const st = isoMount(el, (r) => el.querySelector<HTMLElement>(`.spot[for="r-${r}"]`)!);
    stage.current = st;
    st.scene.addEventListener('click', (e) => {
      const g = (e.target as Element).closest<SVGGElement>('.spk');
      const radio = g && document.getElementById('r-' + g.dataset.role) as HTMLInputElement | null;
      if(radio && !radio.disabled && !radio.checked) radio.click();
    });
    if(document.fonts && document.fonts.ready) document.fonts.ready.then(() => { isoLeads(stage.current); });
    return () => { st.destroy(); stage.current = null; };
  }, []);

  // this device's own model stands where it will play
  useLayoutEffect(() => {
    const st = stage.current;
    if(!st) return;
    for(const r in st.spk){
      const me = r === role, g = st.spk[r];
      isoSetModel(st, r, me ? deviceKind() : null, IS_IOS);
      g.classList.toggle('me', me);
      g.classList.toggle('dis', disabled && !me);
      isoMark(st, r, me, false, me ? .6 : 0);
    }
    labelScene(st);
    isoLeads(st);
  }, [role, disabled, lang]);

  return (
    <div className="stage pick" id="pick" ref={ref}>
      {SPOTS.map(s => [
        <input key={'i' + s.role} className="vh" type="radio" name="role" id={'r-' + s.role} value={s.role}
               checked={role === s.role} disabled={disabled} onChange={() => selectRole(s.role)} />,
        <label key={'l' + s.role} className="spot" htmlFor={'r-' + s.role} data-me={tr('本机', 'THIS DEVICE')}>
          <span className="tile-text"><b>{roleCode(s.role)}</b><span className="tile-name">{s.name()}</span></span>
        </label>,
      ])}
    </div>
  );
}
