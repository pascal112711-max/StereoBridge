<div align="center">

# StereoBridge

**Turn the phones and tablets you already own into a real multi-channel surround system for your Windows PC.**

[中文](README.md) · **English** · [Download v4.4.1](../../releases/latest) · [Get started](#get-started-with-v441) · [Design docs](docs/redesign)

<img src="docs/images/v4.3-demo.gif" alt="StereoBridge v4.3.0 desktop client: dragging the master volume, then scrolling through the room view and the six channel cards" width="100%">

*Over Wi-Fi, in the browser, no app to install.*

![Version](https://img.shields.io/badge/version-v4.4.1-3b82f6)
[![License: MIT](https://img.shields.io/badge/license-MIT-orange.svg)](LICENSE)
![Platform](https://img.shields.io/badge/platform-Windows%2010%20%2F%2011-2b2f36)
![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-2b2f36)
![Clients](https://img.shields.io/badge/clients-iPhone%20%C2%B7%20Android%20%C2%B7%20iPad%20%C2%B7%20tablets-2b2f36)

[What's new](#whats-new-in-v440) · [What it does](#what-it-does) · [Features](#features) · [Quick start](#quick-start) · [Earlier versions](#earlier-versions)

</div>

## What's new in v4.4.0

**The latest version is v4.4.1**: everything in v4.4.0, plus one fix (the camera disappeared after a few uses on slower PCs, and did not fly when Windows has its animation effects turned off). The control panel's room view gets a camera: tap any position and it flies round the room to a close-up, with a device's settings on its own screen. Devices stay in step more steadily, the faint constant ticking is gone, and joining no longer needs a pairing code. The introductions of earlier versions are kept further down under [Earlier versions](#earlier-versions).

| | |
|---|---|
| **Camera** | Tap any position in the room view and the camera flies round the room to it: it turns, comes down from the bird's-eye view to just above eye level and closes in. `←` `→` step to the next position, `Esc` returns to the whole room |
| **Controls on the device's screen** | Where a device stands the camera goes on until its screen fills the frame: channel, swap left/right, locate and test are shown on the screen of the model, ready to use |
| **Device models in real proportions** | Phone, tablet and laptop were remodelled: a phone about 9 : 16, a tablet 4 : 3 on its side, a laptop with a 16 : 10 lid |
| **No pairing code** | Scan, pick a position, play; a phone left on a Bluetooth speaker, with no convenient screen, can join too |
| **No more ticking** | The PC takes Windows' sound into an elastic buffer, and devices close small timing errors by playing up to 0.2 % faster or slower instead of stepping: the ticks from both are gone |
| **Steadier sync** | The delay between devices no longer grows; clock errors from a phone's Wi-Fi power saving are filtered out; a shared buffer that was raised automatically comes back down sooner |
| **A/V sync hint** | The control panel states how far to advance the player's audio, with the number of key presses in VLC, so picture and sound line up in films |

> The camera exists on a wide control panel only (the PC's browser or the desktop client); on phones nothing changes.

<table>
<tr>
<td width="50%"><img src="docs/images/v4.4-room.png" alt="v4.4.0 control panel, the room view: a phone, a tablet and a laptop in their real proportions at their positions"></td>
<td width="50%"><img src="docs/images/v4.4-camera.png" alt="v4.4.0 control panel: the camera close to the tablet in the room, with the tablet's controls shown on the screen of its model"></td>
</tr>
<tr>
<td align="center">The room view: device models in real proportions</td>
<td align="center">Tap a position: the camera flies to the device, and its settings are on its screen</td>
</tr>
</table>

<p align="center">The screenshots show the Chinese interface; <strong>EN</strong> in the top bar switches to English.</p>

### Get started with v4.4.1

1. Download **`StereoBridge-v4.4.1-windows-x64.zip`** from [Releases](../../releases/latest), unzip it and double-click `Start.cmd` (English console) or `启动.cmd` (Chinese console). On the first run Windows Firewall asks: allow **Private networks** only.
2. Scan the QR code in the window with the phone's or tablet's camera, tap where the device stands on the room map and tap **Start playing**.
3. Open the address shown in the window in the PC's browser and choose **Control panel**: drag devices to change their channels, set volumes and offsets, or run auto calibration.

> The program is unsigned; Windows SmartScreen may say "Windows protected your PC" - choose *More info → Run anyway*.
>
> The Windows desktop client (opens straight into the control panel, no console window) has **no installer in this release yet**; build it from source as described under [Option 3](#option-3-the-windows-desktop-client-control-panel) if you want it.

## What it does

StereoBridge captures the **real multi-channel audio** Windows is playing (4.0 / 5.1 / 7.1), splits it by channel and streams each channel over your LAN to a browser on a different device:

```
        iPhone  ──  FL front left           FR front right  ──  Android phone
                         ╲                 ╱
                         PC / centre FC (optional)
                                  you
                         ╱                 ╲
              tablet in landscape: SL rear left + SR rear right (one device, two channels)

             subwoofer LFE (optional): a device connected to a subwoofer / big Bluetooth speaker
```

- The rear channels only come from multi-channel audio Windows really outputs. **Surround is never faked** with L−R tricks or reverb; when the PC only plays stereo, the page tells you.
- The browser is the client: open one address on a phone or tablet, nothing to install.
- Two phones make a stereo pair; add a centre FC and a subwoofer LFE for full 5.1.
- English and Chinese UI: picked from the browser language, switchable at the top right; the PC console follows the Windows display language.

## Features

| | |
|---|---|
| **Scan to join** | The console and the control panel show a QR code; the phone camera opens the page - pick a role and play |
| **Multi-device sync** | One shared timeline and buffer; each device's own output latency (Bluetooth included) is measured and compensated; one-click auto calibration with the PC microphone |
| **Subwoofer** | Plays the LFE channel of 5.1 / 7.1; *bass management* also sends every channel's bass below 120 Hz to it (what an AV receiver does), so stereo music has bass too; 120 Hz Linkwitz-Riley low-pass on the PC |
| **Room view** | An isometric living room: connected devices appear at their positions as a phone / tablet / laptop model; drag a device to change its channel, tap it to swap left/right, locate it (flash + beep) or test it; tap any position and the camera flies round the room to a close-up in front of it, with a device's controls shown on the screen of its model (`←` `→` move between positions, `Esc` returns to the whole room) |
| **Front stereo** | One device plays front left + right (FL+FR), e.g. a laptop or TV speaker; the same for the rear (SL+SR) |
| **Control panel** | All six channels on one screen: live levels, device, status light, round trip / buffer / output delay; per-channel volume, mute, delay offset; master volume; test every channel; per-device diagnostics |
| **Adaptive buffer** | Raised automatically on dropouts, then glides back to your value once the network is stable - inaudibly |
| **No distortion** | Peak limiter + soft clipping on the PC and an output limiter on every device (never clips); *Speaker maximum* sets each speaker's own ceiling, with a test sound; speaker protection removes deep bass; real-time priority capture that rides out a busy PC |
| **Smooth** | Phones / tablets use the stable output mode and a bigger buffer that grows on dropouts; animations adapt to the device and pause while it plays |
| **Made for phones** | Plays with the iPhone silent switch on; lock-screen / notification controls; resumes after calls or other apps; duplicate-role warning; tablets remember left/right per orientation |
| **Honest signal status** | Always labelled "PCM channel-based (not Dolby Atmos)"; missing rear / centre / LFE signal is shown as such |
| **Bilingual** | English / Chinese page, server messages, calibration results and console output |
| **LAN only** | No pairing code, so devices without a screen (e.g. a phone on a Bluetooth speaker) join directly; audio never leaves your local network |

## Quick start

### Option 1: release build (recommended)

1. Download `StereoBridge-v*-windows-x64.zip` from [Releases](../../releases/latest) and unzip it anywhere.
2. Double-click **`Start.cmd`** (English console) or `启动.cmd` (Chinese console). On the first run Windows Firewall asks: allow **Private networks** only.
3. Scan the QR code in the window with a phone camera, tap where the device stands on the room map (FL / FR / FL+FR / SL+SR / FC / LFE …) and tap **Start playing**.
4. Open the same address in the PC's browser and choose **Control panel**: drag a device in the room view to change its channel, tap it to swap left/right, locate or test it; set volumes and offsets and run auto calibration.
5. A device crackles or stutters: reload its page, then in *Advanced settings → Speaker maximum* tap *Test the maximum* and lower the limit until the test sounds clean.

> The release is an unsigned single-file program; Windows SmartScreen may say "Windows protected your PC" - choose *More info → Run anyway*, or run from source.

### Option 2: from source

Requires Windows 10 / 11 and Python 3.11–3.13.

```powershell
git clone https://github.com/pascal112711-max/StereoBridge.git
cd StereoBridge
.\run-stereo.ps1 --demo4 --host 0.0.0.0     # four test tones first, to check the devices connect
.\run-stereo.ps1 --host 0.0.0.0             # the real system sound
```

The first run creates `.venv` and installs the dependencies. Common options:

| Option | Effect |
|---|---|
| `--demo` / `--demo4` | Stereo / four-channel test tones (no multi-channel sound card needed) |
| `--probe` | List playback devices and channel counts: is real surround available? |
| `--play-test` | Play a tone on each physical channel of the default output |
| `--host IP` / `--port N` | Listen address, default `0.0.0.0:8765` |
| `--lang en` / `--lang zh` | Console language (default: the Windows display language) |
| `--lfe-mix` | Fold LFE into FL/FR while no subwoofer device is connected |
| `--no-persist` | Do not read or write the local settings file |

### Option 3: the Windows desktop client (control panel)

The PC side does not need a browser either: `client/` holds a desktop client (Tauri 2 + WebView2) that starts the audio service by itself and opens straight into the control panel; *Add a device* shows the QR code. Phones and tablets still join from their browser - nothing to install.

The desktop client's installer is not on [Releases](../../releases/latest) yet; build it yourself if you want it. The installer it produces carries the audio service, so the PC it is installed on does not need Python. Building it needs Python 3.11–3.13, Node 20+, pnpm and Rust:

```powershell
.\build-release.ps1 -Desktop     # the release zip, plus release\StereoBridge-Desktop-v<version>-windows-x64-setup.exe
```

The script builds and smoke-tests `StereoBridge.exe` first, then puts that file into the desktop client's installer as its audio service. Run the installer and open StereoBridge from the Start menu; it installs for the current user into `%LOCALAPPDATA%\StereoBridge` (no administrator rights needed), and the settings are kept in that folder too (uninstalling leaves them). The installer is unsigned as well: handle the SmartScreen and firewall prompts as in option 1.

To work on the client alone, build it by itself; the program and installer you get this way come without the audio service:

```powershell
pnpm --dir client install                      # needs Node 20+, pnpm and Rust
pnpm --dir client desktop:build                # client\src-tauri\target\release\StereoBridge-Desktop.exe and an installer
```

The client looks for the audio service in this order: the `STEREOBRIDGE_SERVER` environment variable (path of a `StereoBridge.exe` or a `server.py`) → `StereoBridge.exe` or `stereobridge-server.exe` next to the client (the installer ships the latter) → `server.py` in the source checkout it lives in (run with `.venv`, `py -3`, or the interpreter named by `STEREOBRIDGE_PYTHON`). If a StereoBridge service already answers on port 8765, it simply connects to that one.

### Option 4: the Android app (phone / tablet side)

Phones and tablets can also do without a browser: `android/` holds an Android app (StereoBridge Speaker). It shows **the same device page** a browser does - the app is a WebView that loads `http://<PC IP>:8765/` from the PC - so roles, playback, the Advanced settings ("Speaker maximum", speaker protection), effect levels, the automatic output buffer, the limiter and everything else behave exactly as in the browser, the app needs no update when the PC side is updated, and the protocol is unchanged. What the app adds:

- **Finding the PC**: it reconnects to the last PC; failing that it tries the Windows hotspot address `192.168.137.1:8765`, the network's gateway, then every address of this device's `/24` network (asking only `/health`). You can also scan the QR code shown on the PC or type the address; `https://…` is turned into `http://`. Scanning the PC's QR code with the system camera can open it in the app too.
- **Playing with the screen locked or another app in front**: once playing it runs a "media playback" foreground service (player controls and Stop in the notification and on the lock screen), holds a CPU wake lock and Wi-Fi locks (no Wi-Fi power saving) while playing, keeps the page's process at high priority, and never pauses the page in the background. The first time it plays it offers to turn off battery optimisation for the app; Huawei / Honor, Xiaomi, OPPO, vivo and similar phones also need StereoBridge allowed to run in the background under "App launch" / "Battery" in the system settings.
- **http only**: cleartext http is allowed (`usesCleartextTraffic` + `network_security_config`); https is not used. On the PC's hotspot, if Android decides it has "no internet", the app keeps its own traffic on that Wi-Fi instead of letting the system send it over mobile data.
- Back: while playing, goes to the background and keeps playing; otherwise returns to the connect screen (to switch PCs, or reconnect to reload the page).
- **Song title and cover**: the notification, the lock screen and Xiaomi's island show the title, artist and album cover of what the PC is playing (NetEase Cloud Music, QQ Music, Apple Music, Spotify, browsers: any player whose title shows in the Windows volume flyout). Without a cover it shows the picture chosen under "Choose a picture" on the connect screen, or the StereoBridge default cover. The title comes from new read-only addresses on the PC, `/nowplaying` and `/nowplaying/art` (the audio protocol is unchanged and the browser page does not use them), which need the `winrt-*` packages added to `requirements.txt`; without them, or with an older StereoBridge on the PC, the app plays as before and shows its role instead.

Needs Android 7.0 or later (not HarmonyOS NEXT, which runs native HarmonyOS apps only). The app is not on Releases yet; build the debug APK yourself:

```powershell
.\android\setup-android-tools.ps1     # once: downloads the Android SDK (about 270 MB, from dl.google.com) after asking you to accept its terms
.\android\build-android.ps1           # writes release\StereoBridge-Android-v<version>-debug.apk
```

What the build needs:

| Tool | What for | How to get it |
|---|---|---|
| JDK 17-25 | runs Gradle and the Android build tools | `winget install EclipseAdoptium.Temurin.21.JDK` (Temurin 25 works too); the scripts look in the usual folders, or set `JAVA_HOME` |
| Android SDK | platform android-36, build-tools 36.1.0, platform-tools | run `setup-android-tools.ps1`; it installs into `%LOCALAPPDATA%\Android\Sdk` (where Android Studio keeps it), so an existing Android Studio SDK works as well |
| Gradle 9.9.3 | the build system | nothing to install: `android\gradlew.bat` downloads it on the first build (about 140 MB) and caches it with the Android Gradle plugin in `%USERPROFILE%\.gradle` |

Node, pnpm and Android Studio are not needed. Build output goes to `%LOCALAPPDATA%\StereoBridge\android-build`, not into the repository (so OneDrive does not sync it); when the repository path contains non-ASCII characters the script builds through a temporary drive letter (`subst`). You can also open the `android/` folder in Android Studio.

Installing: copy the APK to the phone (cable, a file-transfer app, ...), open it there and allow installing apps from unknown sources. A debug APK is signed with a debug key generated on the building PC, so an APK built on another PC cannot update it in place: uninstall the old one first.

### Getting multi-channel audio out of Windows

Run `--probe` to see how many channels the default playback device has. With only 2, configure it as Quadraphonic / 5.1 / 7.1 in *Sound settings → Configure speakers*, or use a multi-channel virtual sound card, and set the player's output to multi-channel too.

## How it works

```
Windows default output ──WASAPI loopback──▶ channel routing (4/6/8 → FL FR SL SR FC · LFE 120 Hz low-pass)
   ──▶ gain ramp · limiter · de-click ──▶ 20 ms PCM packets (frame index + PC clock)
   ──▶ WebSocket ──▶ each browser: clock sync · shared buffer · output latency compensation ──▶ speaker
```

- Protocol: 48 kHz / 16-bit PCM, 960 frames per packet; header `uint32 frame index + float64 PC clock ms`.
- Sync: every device measures its clock offset to the PC repeatedly and steers its playhead to "when this frame must leave the speaker"; small errors are corrected slowly, large ones by a jump.
- Calibration: a ~40 ms chirp is played on each channel in turn and recorded with the PC microphone; cross-correlation gives each device's real arrival time.

## Project layout

```
server.py           audio capture, HTTP/WebSocket server, adaptive buffer, calibration, CLI
surround.py         routing, packets, clock mapping, limiter/de-click, subwoofer low-pass, calibration maths (pure NumPy)
nowplaying.py       what the PC plays (Windows media controls), its synced lyrics (LRCLIB) and the beats: the devices' lyrics on water, and /nowplaying for the Android app
qr.py               pure-Python QR encoder (scan to join, no extra dependency)
client/             front-end source (React + TypeScript + Vite): device page, control panel, room view, English/Chinese; client/src-tauri is the Windows desktop client
web/                the built front end (generated from client/ and committed; server.py sends it to browsers, no Node needed to run)
android/            the Android app (speaker side): a WebView on the PC's device page plus a foreground service for background playback; see option 4
tests/              unit tests and Playwright browser end-to-end tests
docs/redesign/      PRFAQ, PRD, design, backend iteration notes (Chinese)
build-release.ps1   builds the Windows release package
```

## Development and tests

```powershell
.\run-tests.ps1          # unit tests (installs pytest on first use)
.\run-tests.ps1 -E2E     # plus the browser end-to-end test (needs playwright==1.58.0 and Chromium)
.\build-release.ps1      # tests, then release\StereoBridge-v<version>-windows-x64.zip
.\build-release.ps1 -Desktop   # the same, plus the desktop client's installer (see option 3)
```

Node (20+) and pnpm are only needed to change the front end:

```powershell
pnpm --dir client install    # front-end dependencies
pnpm --dir client dev        # dev server (http://localhost:5173, proxied to a server.py running on port 8765)
pnpm --dir client build      # type-check and regenerate web/; build after changing client/, then run the tests above
```

## Known limitations

- Windows only (WASAPI loopback capture); without multi-channel output from the PC the rear channels are silent.
- The page runs over plain `http://` on the LAN, so it uses `ScriptProcessorNode` (audio computed on the page's main thread) and cannot keep the screen on; animations pause and buffers grow while a device plays to avoid dropouts; iOS may pause audio when locked.
- Sync is close alignment (a few to ~15 ms after calibration) with an overall buffer delay: fine for films and music, not for latency-sensitive games.
- A phone's own speaker cannot reproduce subwoofer bass: connect the LFE device to a subwoofer, amplifier or large Bluetooth speaker.
- No Dolby Atmos: Windows loopback only exposes the already-rendered speaker channels, without object metadata.
- There is no pairing code: any device on the same network can join, listen to the PC and open the control panel, and the stream is not encrypted. Use it on the PC's own hotspot or a trusted network only, never on a public one.

## Earlier versions

The latest version is **v4.4.1**, introduced at the top under [What's new](#whats-new-in-v440). The introductions of earlier versions are kept here; the full notes of every release are in [`docs/release-notes/`](docs/release-notes).

### v4.3.0 · new interface and the Windows desktop client

The whole page rewritten in React + TypeScript: a light / dark appearance that follows the system, a two-column console (room view + controls) on wide screens, status and the main actions pinned to the bottom on phones, fonts shipped with the page (fully offline); the Windows desktop client (opens straight into the control panel, starts the audio service by itself, *Add a device* to scan and join); on the PC, 20 ms packets and clock-sync replies paced by a high-resolution clock (median deviation of the packet spacing from 4.4 ms to 0.5 ms), packets built only for connected devices and less CPU in the capture thread (measured on the development PC). [Full notes](docs/release-notes/v4.3.0.md)

<p align="center"><img src="docs/images/v4.3-add-device.png" alt="v4.3.0 desktop client: the Add a device sheet over the control panel, with the QR code, the pairing code and the LAN addresses" width="100%"></p>
<p align="center">The desktop client of v4.3.0: <em>Add a device</em>, scan with the phone, done</p>

<table>
<tr>
<td width="50%"><img src="docs/images/v4.3-room.png" alt="v4.3.0 control panel: the isometric room view; on the right the master volume, shared buffer, adaptive buffer and auto calibration"></td>
<td width="50%"><img src="docs/images/v4.3-channels.png" alt="v4.3.0 control panel: volume, offset, mute and test for each of the six channels; a notice says the PC is only playing stereo"></td>
</tr>
<tr>
<td align="center">The room view, with master volume, buffer and auto calibration</td>
<td align="center">Volume, offset, mute and test per channel; plain stereo from the PC is reported as such</td>
</tr>
</table>

### v4.2.0 · room view, front stereo, no distortion

Cyberpunk interface and the isometric room view (device models by type, drag to change a channel, swap left/right, locate, test); front stereo FL+FR; the stable output mode on phones / tablets, an output buffer that grows on dropouts, an output limiter that never clips, *Speaker maximum* with a test sound; a high-priority capture thread on the PC; per-device diagnostics. [Full notes](docs/release-notes/v4.2.0.md)

<p align="center"><img src="docs/images/3.png" alt="The control panel's room view: devices stand at their channels in an isometric living room, labelled with their names" width="100%"></p>
<p align="center">Control panel: the room view (drag a device to change its channel)</p>

<table>
<tr>
<td width="62%"><img src="docs/images/1.png" alt="Device page: picking this device's position on the room map"></td>
<td width="38%"><img src="docs/images/2.png" alt="The console on the PC: pairing code, QR code to join and the connection log"></td>
</tr>
<tr>
<td align="center">Device page: pick the position on the room map → start</td>
<td align="center">On the PC: scan to join and the connection log</td>
</tr>
</table>

### v4.1.0 · subwoofer (LFE) and English interface

A subwoofer role (the real LFE channel plus optional bass management, 120 Hz Linkwitz-Riley low-pass, 80 Hz test tone); English / Chinese page (picked automatically, switchable by hand), bilingual server messages and console; the English launcher `Start.cmd` and `README-EN.txt` in the release package. [Full notes](docs/release-notes/v4.1.0.md)

### v4.0.0 · real multi-channel surround

Real 4 / 6 / 8 channels → FL / FR / SL / SR; rear stereo on one tablet (SL+SR); the control panel (levels, status, volume, mute, per-channel offset); shared buffer, adaptive buffer, auto calibration with the PC microphone; limiter and de-click; scan to join. [Full notes](docs/release-notes/v4.0.0.md)

<p align="center"><img src="docs/images/ex.gif" alt="StereoBridge control panel: live levels, volume, offsets and status for every channel" width="100%"></p>
<p align="center">The web control panel of the early versions</p>

The older v0.x versions and the change list of every version are in the (Chinese) [user manual](README-中文.md).

## License

[MIT](LICENSE) © 2026 pascal112711-max. Dependencies (aiohttp, NumPy, SoundCard, …) keep their own licences, which ship with the release package. Masthead images on the page of v4.2 and earlier come from [Lorem Picsum](https://picsum.photos) (Unsplash licence).
