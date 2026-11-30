// Channels and roles.  The protocol names are fixed (see server.py VALID_ROLES / surround.ALL_ROLES).
import { tr, getLang } from '../i18n';

export { RATE, CAPACITY } from './audio';
export const ROLES = ['FL', 'FR', 'SL', 'SR', 'FC', 'LFE'] as const;
export const OPTIONAL: readonly string[] = ['FC', 'LFE'];   // without such a device the centre is folded into FL/FR, LFE is dropped

export type Channel = (typeof ROLES)[number];
export type PairRole = 'FRONT' | 'REAR';
export type Role = Channel | PairRole | 'CONTROL';

/** One device playing two channels as a stereo pair. */
export const PAIRS: Record<PairRole, [Channel, Channel]> = {FRONT: ['FL', 'FR'], REAR: ['SL', 'SR']};
export const ASSIGNABLE: Role[] = ['FL', 'FR', 'FRONT', 'FC', 'LFE', 'SL', 'SR', 'REAR'];
export const ALL_PICKABLE: Role[] = [...ASSIGNABLE, 'CONTROL'];

export function isChannel(r: string): r is Channel { return (ROLES as readonly string[]).includes(r); }
export function isPair(r: string): r is PairRole { return r === 'FRONT' || r === 'REAR'; }
export function isRole(r: string): r is Role { return isChannel(r) || isPair(r) || r === 'CONTROL'; }
export function pairOf(role: string): [Channel, Channel] { return isPair(role) ? PAIRS[role] : PAIRS.REAR; }
export function channelsFor(role: string): Channel[] { return isPair(role) ? PAIRS[role].slice() : isChannel(role) ? [role] : []; }
export function isRear(role: string): boolean { return role === 'SL' || role === 'SR' || role === 'REAR'; }
export function roleCode(role: string): string { return isPair(role) ? PAIRS[role].join('+') : role; }

const NAMES: Record<'zh' | 'en', Record<Channel, string>> = {
  zh: {FL: '前左', FR: '前右', SL: '后左', SR: '后右', FC: '前中', LFE: '低音炮'},   // i18n-ok: the English table is the next line
  en: {FL: 'Front left', FR: 'Front right', SL: 'Rear left', SR: 'Rear right', FC: 'Centre', LFE: 'Subwoofer'},
};
export function roleName(ch: string): string { return isChannel(ch) ? NAMES[getLang()][ch] : ch; }
export function roleLabel(role: string): string {
  if(role === 'REAR') return tr('后置立体声', 'Rear stereo');
  if(role === 'FRONT') return tr('前置立体声', 'Front stereo');
  if(role === 'CONTROL') return tr('控制面板', 'Control panel');
  return roleName(role) + ' ' + role;
}
export function roleShort(role: string): string {
  return isPair(role) ? PAIRS[role].join('+') : role === 'CONTROL' ? tr('面板', 'Panel') : role;
}
export function layoutName(l: string): string {
  const m: Record<string, string> = {quad: tr('4.0（四声道）', '4.0 (quad)'), '5.1': '5.1', '7.1': '7.1', stereo: tr('立体声', 'stereo'), mono: tr('单声道', 'mono')};
  return m[l] || l;
}
export function roleDesc(role: string): string {
  const m: Record<string, string> = {
    FL: tr('放在你左前方的设备，播放前左声道。', 'The device in front of you on the left: plays the front left channel.'),
    FR: tr('放在你右前方的设备，播放前右声道。', 'The device in front of you on the right: plays the front right channel.'),
    FRONT: tr('一台设备同时播放前左和前右，例如笔记本、电视音箱或横放的平板。', 'One device plays both front left and front right, e.g. a laptop, a TV speaker or a tablet in landscape.'),
    FC: tr('放在屏幕正下方，播放真正的中置声道（对白、人声）；例如电脑自己的喇叭。', 'Right under the screen: plays the real centre channel (dialogue, vocals), e.g. the PC\'s own speakers.'),
    LFE: tr('接了低音音箱或大蓝牙音箱的设备，播放低频效果声道和各声道的重低音。', 'A device connected to a subwoofer or a big Bluetooth speaker: plays the LFE channel and the deep bass of every channel.'),
    SL: tr('放在你左后方的设备，播放后左声道。', 'The device behind you on the left: plays the rear left channel.'),
    SR: tr('放在你右后方的设备，播放后右声道。', 'The device behind you on the right: plays the rear right channel.'),
    REAR: tr('一台平板横放在你身后，同时播放后左和后右。', 'A tablet in landscape behind you plays both rear left and rear right.'),
    CONTROL: tr('查看各声道的音量、状态，统一管理所有设备。', 'See every channel\'s level and status and manage every device.'),
  };
  return m[role] || '';
}
