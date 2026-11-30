StereoBridge {VERSION} · Windows release
Turn phones and tablets into multi-channel surround speakers for a Windows PC.

1. Quick start
1. Unzip anywhere and double-click "Start.cmd" (English console) or "启动.cmd" (Chinese console).
   On the first run Windows Firewall asks for network access: allow it on Private networks only.
2. Scan the QR code in the window with a phone camera; the player page opens (no pairing code needed). The QR code
   opens the https page: on the first visit the browser warns "not secure / not private" because the certificate
   was made by this PC - tap Advanced -> Proceed, once per device. On https the page plays on the browser's audio
   thread and stays in step more closely; the http address in the window still works (the older way).
3. Give every device a different role (tap where it stands on the room map): front left FL / front right FR /
   front stereo FL+FR (one laptop or TV speaker plays both) / rear stereo SL+SR (tablet) / centre FC (optional) /
   subwoofer LFE (optional, a device connected to a subwoofer), then tap "Start playing".
   The page follows the browser language; the button at the top right switches between English and Chinese.
4. Open the address shown in the window in the PC's browser and choose "Control panel": drag a device in the
   room view to change its channel, tap it to swap left/right, locate it (flash + beep) or test it; set volumes,
   offsets and run "Auto calibrate".
Keep the console window open; Ctrl+C or closing it stops the service.

2. Other launchers (the Chinese file names, in English)
- 启动-Windows热点.cmd = Start on the Windows Mobile Hotspot (192.168.137.1) only.
- 测试环绕声.cmd       = four test tones, no multi-channel sound card needed (StereoBridge.exe --demo4).
- 检测声卡.cmd         = list playback devices and channel counts (StereoBridge.exe --probe).
- 测试系统声道.cmd     = play each physical channel of the default output (StereoBridge.exe --play-test).
- Add --lang en to any of them for an English console; StereoBridge.exe --help lists every option.

3. Getting multi-channel audio out of Windows
The rear channels only come from multi-channel audio Windows really outputs. If --probe shows 2 channels:
configure the default playback device as Quadraphonic / 5.1 / 7.1 in Sound settings (or use a multi-channel
virtual sound card), and set the player / game output to multi-channel too. With plain stereo the page says so;
surround is never faked. The subwoofer still gets bass from stereo while "Bass management" is on.

4. Files
- StereoBridge.exe: the program (single file, no Python needed).
- stereobridge-settings.json (control panel settings) is created here on the first run; delete it to reset.
- stereobridge-cert.pem / stereobridge-key.pem / stereobridge-cert.json: this PC's certificate for the https page,
  made automatically and renewed when the PC's network address changes or it is about to expire (the phones warn
  once more then). Delete them to make a new one on the next start.
- LICENSE.txt: MIT licence of this project; licenses\: licences of the bundled third-party components.

5. Notes
- The program is not code-signed; Windows SmartScreen may say "Windows protected your PC" - choose
  "More info -> Run anyway".
- There is no pairing code: any device on the same network can join, listen to the PC and open the control panel, and the stream is not encrypted. Use it on the PC's own hotspot or a trusted network only, never on a public one. (The https page is encrypted, but its certificate is made by this PC and proves no identity.)
- iPhone: Safari may still pause when the screen is locked or another app is opened; it resumes on return.
- Crackle, noise or stutter on a device: 1) reload its page; 2) Advanced settings -> Speaker maximum: set the
  device volume as usual, tap "Test the maximum" and move the slider left until the test sounds clean;
  3) Advanced settings -> Animation effects: Off; 4) do not turn a channel's volume very low in the control panel
  (the device then needs full volume and small speakers distort). "Capture hiccups" in the console window means
  the PC is too busy: close CPU-heavy programs.

Project page and source: https://github.com/pascal112711-max/StereoBridge
