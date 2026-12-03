<div align="center">

# StereoBridge

**把闲置的手机和平板，变成 Windows 电脑的多声道环绕声音箱。**

**中文** · [English](README.en.md) · [下载 v4.4.1](../../releases/latest) · [快速上手](#v441-快速上手) · [详细使用手册](README-中文.md)

<img src="docs/images/v4.3-demo.gif" alt="StereoBridge v4.3.0 桌面客户端演示：拖动总音量，浏览房间布局和六个声道的调节卡片" width="100%">

*Turn the phones and tablets you already own into a real 4.0 / 5.1 surround system for your Windows PC — over Wi-Fi, in the browser, no app to install.*

![Version](https://img.shields.io/badge/version-v4.4.1-3b82f6)
[![License: MIT](https://img.shields.io/badge/license-MIT-orange.svg)](LICENSE)
![Platform](https://img.shields.io/badge/platform-Windows%2010%20%2F%2011-2b2f36)
![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-2b2f36)
![Clients](https://img.shields.io/badge/clients-iPhone%20%C2%B7%20Android%20%C2%B7%20iPad%20%C2%B7%20%E5%B9%B3%E6%9D%BF-2b2f36)

[新版亮点](#v440-新版亮点) · [它能做什么](#它能做什么) · [特性](#特性) · [快速开始](#快速开始) · [历史版本](#历史版本) · [设计与技术文档](docs/redesign)

</div>

## v4.4.0 新版亮点

**当前最新版本是 v4.4.1**：v4.4.0 的全部功能，加上一个修复（运镜在较慢的电脑上用几次就消失，以及 Windows 关闭“动画效果”时不飞）。控制面板的房间布局有了镜头：点任意一个位置，镜头绕着房间飞过去给一个特写，设备的设置就显示在它自己的屏幕上。设备之间的同步更稳，持续的轻微嘀嗒声没有了，加入也不再需要配对码。以前各版本的介绍保留在页面下方的[历史版本](#历史版本)。

| | |
|---|---|
| **运镜** | 在房间布局里点任意一个位置，镜头绕着房间飞到它正前方：一边转向，一边从俯视压低到接近平视并推近。`←` `→` 转到相邻位置，`Esc` 回到整间房 |
| **设置就在设备的屏幕上** | 位置上有设备时，镜头一直推到它的屏幕占满画面，改声道、交换左右、定位、测试都显示在模型的屏幕上，直接点 |
| **设备模型按真实比例** | 手机、平板、笔记本重新建模：手机约 9 : 16，平板横放约 4 : 3，笔记本屏幕约 16 : 10 |
| **不需要配对码** | 扫码、选位置就能播放；接着蓝牙音箱、不方便操作屏幕的手机也能直接加入 |
| **不再嘀嗒** | 电脑端用弹性缓冲接住 Windows 的声音，设备端用微调播放速度（最多 0.2 %）代替跳帧来对齐，两处的嘀嗒声都没有了 |
| **同步更稳** | 设备之间的延迟不再越拉越大；手机 Wi-Fi 省电造成的对时偏差被滤掉；自动加大的共享缓冲会更快降回来 |
| **影音同步提示** | 控制面板直接告诉你播放器的音频要提前多少毫秒，并换算成 VLC 的按键次数，看电影时声画对得上 |

> 运镜只在宽屏的控制面板上有（电脑浏览器或桌面客户端）；手机上的界面和以前一样。

<table>
<tr>
<td width="50%"><img src="docs/images/v4.4-room.png" alt="v4.4.0 控制面板的房间布局：手机、平板和笔记本按真实比例站在各自的位置上"></td>
<td width="50%"><img src="docs/images/v4.4-camera.png" alt="v4.4.0 控制面板：镜头推近到房间里的平板，它的操作面板显示在模型的屏幕上"></td>
</tr>
<tr>
<td align="center">房间布局：设备模型按真实比例</td>
<td align="center">点一下位置，镜头飞到设备面前，设置就在它的屏幕上</td>
</tr>
</table>

### v4.4.1 快速上手

1. 到 [Releases](../../releases/latest) 下载 **`StereoBridge-v4.4.1-windows-x64.zip`**，解压后双击 `启动.cmd`（中文控制台）或 `Start.cmd`（English console）。第一次运行时 Windows 防火墙会询问，请只在**专用网络**中允许。
2. 用手机或平板的相机扫描窗口里的二维码，在房间图上点这台设备所在的位置，再点「开始接收并播放」。
3. 电脑浏览器打开窗口里显示的地址，选择「控制面板」：拖动设备换声道，调节各声道的音量和补偿，或运行自动校准。

> 程序没有签名，Windows SmartScreen 可能提示“已保护你的电脑”，点「更多信息 → 仍要运行」即可。
>
> Windows 桌面客户端（打开就是控制面板，不需要黑色窗口）这一版**还没有提供安装包**，需要的话可以按下方「[方式三](#方式三windows-桌面客户端控制面板)」从源码构建。

## 它能做什么

StereoBridge 捕获 Windows 正在播放的**真实多声道音频**（4.0 / 5.1 / 7.1），按声道拆开，通过局域网实时发到每台设备的浏览器里播放：

```
        iPhone  ──  FL 前左                 FR 前右  ──  安卓手机
                         ╲                 ╱
                           电脑 / 中置 FC（可选）
                                  你
                         ╱                 ╲
                  平板横放：SL 后左  +  SR 后右（一台设备播两路）

            低音炮 LFE（可选）：一台接了低音音箱 / 大蓝牙音箱的设备
```

- 后置声道只来自 Windows 真正输出的多声道，**不会用 L−R、混响之类的算法伪造环绕声**；电脑只输出立体声时，界面会明确告诉你。
- 浏览器即客户端：手机、平板打开一个网址就能用，不需要安装任何 App。
- 只用两部手机时，就是一套左右立体声；加上前中 FC 和低音炮 LFE，就是完整的 5.1。
- 界面支持中文和英文：按浏览器语言自动选择，右上角一键切换；电脑端控制台跟随 Windows 显示语言。

## 特性

| | |
|---|---|
| **扫码即连** | 启动后控制台和控制面板都会显示二维码，手机相机一扫就打开页面，选好角色即可播放 |
| **多设备同步** | 统一时间轴 + 共享缓冲；自动测出并补偿每台设备自身的输出延迟（含蓝牙耳机 / 音箱）；可用电脑麦克风一键自动校准 |
| **低音炮 LFE** | 播放 5.1 / 7.1 的低频效果声道；“低音管理”把各声道 120 Hz 以下的低音也送给低音炮（AV 功放的标准做法），普通立体声音乐也有低音；电脑端 120 Hz Linkwitz-Riley 低通 |
| **房间布局** | 等距 3D 客厅：已连接的设备自动出现在各自位置，模型随设备类型（手机 / 平板 / 电脑）变化；拖动设备即可换声道，点一下可交换左右、定位（闪屏 + 嘀声）、测试；点任意位置，镜头会绕着房间飞到它正前方给一个特写，设备的操作面板就显示在模型的屏幕上（`←` `→` 切换位置，`Esc` 返回全景） |
| **前置立体声** | 一台设备同时播放前左 + 前右（FL+FR），例如笔记本或电视音箱；后置同理（SL+SR） |
| **控制面板** | 一屏看全六个声道：实时电平、设备、状态灯、往返 / 余量 / 输出延迟；独立音量、静音、延迟补偿；总音量；依次测试；每台设备的诊断信息 |
| **自适应缓冲** | 网络卡顿时自动加大缓冲；网络稳定后再平滑降回你设定的值，过程中听不出变化 |
| **不破音** | 电脑端峰值限幅 + 软削波，设备端输出限幅（永不削波）；「喇叭最大音量」按自己喇叭的承受力设上限并可试听；小喇叭保护去掉重低音；采集线程高优先级 + 防抖，电脑忙时也不断续 |
| **流畅** | 手机 / 平板用稳定播放模式和更大缓冲，断音时自动加大；动画按性能自适应，播放时自动暂停装饰动画 |
| **为手机优化** | iPhone 静音开关打开也能出声；锁屏 / 通知栏播放控制；被来电或其他 App 打断后自动恢复；角色重复提示；平板转向后自动换回左右设置 |
| **诚实的信号提示** | 始终标注“PCM 声道型 4.0（不是 Dolby Atmos）”；没有后置 / 中置信号时如实显示 |
| **中英双语** | 网页按浏览器语言自动切换，也可手动切换并记住；服务端提示、校准结果、控制台输出都有中英文 |
| **局域网自用** | 免配对码，没有屏幕的设备（如接着蓝牙音箱的手机）也能直接加入；数据只在你的局域网内传输 |

## 快速开始

### 方式一：下载发布版（推荐）

1. 到 [Releases](../../releases/latest) 下载 `StereoBridge-v*-windows-x64.zip`，解压到任意文件夹（建议英文路径）。
2. 双击 **`启动.cmd`**（或直接双击 `StereoBridge.exe`）。第一次运行时 Windows 防火墙会询问，请只在**专用网络**中允许。
3. 用手机相机扫描窗口里的二维码，在房间图上点这台设备所在的位置（FL / FR / FL+FR / SL+SR / FC / LFE …），点「开始接收并播放」。
4. 电脑浏览器打开同一地址并选择「控制面板」：在房间布局里拖动设备即可换声道，点设备可交换左右、定位、测试；还能调节音量、补偿并运行自动校准。
5. 某台设备有噼啪声或卡顿：先刷新页面，再到「高级设置 → 喇叭最大音量」点「试听最大音量」把上限调到不破音；详见 [使用手册](README-中文.md) 第三节。

> 发布版是未签名的单文件程序，Windows SmartScreen 可能提示“已保护你的电脑”，点「更多信息 → 仍要运行」即可。也可以按方式二从源码运行。

### 方式二：从源码运行

需要 Windows 10 / 11 和 Python 3.11–3.13。

```powershell
git clone https://github.com/pascal112711-max/StereoBridge.git
cd StereoBridge
.\run-stereo.ps1 --demo4 --host 0.0.0.0     # 先用四声道测试音验证连接
.\run-stereo.ps1 --host 0.0.0.0             # 播放真实的系统声音
```

首次运行会自动创建 `.venv` 并安装依赖。常用参数：

| 参数 | 作用 |
|---|---|
| `--demo` / `--demo4` | 立体声 / 四声道测试音（不需要多声道声卡） |
| `--probe` | 列出播放设备和声道数，判断能否得到真实 4.0 |
| `--play-test` | 通过电脑默认输出逐个物理声道播放测试音 |
| `--host IP` / `--port N` | 监听地址，默认 `0.0.0.0:8765` |
| `--no-persist` | 不读写本机设置文件 |
| `--lang zh` / `--lang en` | 控制台语言（默认跟随 Windows 显示语言） |

### 方式三：Windows 桌面客户端（控制面板）

电脑这一端也可以不用浏览器：`client/` 里是一个桌面客户端（Tauri 2 + WebView2），打开后自动启动音频服务并直接显示控制面板，「添加设备」里有二维码。手机和平板仍然用浏览器扫码加入，不需要安装任何东西。

桌面客户端的安装包暂未在 [Releases](../../releases/latest) 提供，需要的话可以自己构建。构建出的安装包自带音频服务，安装它的电脑上不需要另外安装 Python；构建它需要 Python 3.11–3.13、Node 20+、pnpm 和 Rust：

```powershell
.\build-release.ps1 -Desktop     # 发布版 zip，再加 release\StereoBridge-Desktop-v<版本>-windows-x64-setup.exe
```

脚本先构建并冒烟测试 `StereoBridge.exe`，再把这个文件作为音频服务打进桌面客户端的安装包。运行安装包后从开始菜单打开 StereoBridge 即可；它装在当前用户的 `%LOCALAPPDATA%\StereoBridge`（不需要管理员权限），设置也保存在这个文件夹里（卸载时不会删除）。安装包同样没有签名，SmartScreen 和防火墙的提示按方式一处理。

只改客户端本身时可以单独构建，这样得到的程序和安装包不带音频服务：

```powershell
pnpm --dir client install                      # 需要 Node 20+、pnpm 和 Rust
pnpm --dir client desktop:build                # 生成 client\src-tauri\target\release\StereoBridge-Desktop.exe 和安装包
```

客户端按以下顺序寻找音频服务：环境变量 `STEREOBRIDGE_SERVER`（`StereoBridge.exe` 或 `server.py` 的路径）→ 与客户端同目录的 `StereoBridge.exe` 或 `stereobridge-server.exe`（安装包里带的就是后者）→ 所在源码目录里的 `server.py`（用 `.venv`、`py -3` 或 `STEREOBRIDGE_PYTHON` 指定的解释器运行）。如果 8765 端口上已经有一个 StereoBridge 服务在运行，就直接连接它。

### 方式四：安卓 App（手机 / 平板这一端）

手机和平板也可以不用浏览器：`android/` 里是一个安卓 App（StereoBridge 音箱）。它和浏览器打开的是**同一个设备页面**——App 里装的是一个 WebView，直接加载电脑上 `http://<电脑IP>:8765/` 的页面，所以选角色、播放、高级设置里的「喇叭最大音量」「小喇叭保护」、动画档位、输出缓冲自动加大、限幅等功能和网页完全一致，电脑端更新后 App 不用重新安装，协议也没有任何改动。App 额外做的事：

- **找到电脑**：打开时先连上次的电脑；连不上就依次试 Windows 热点地址 `192.168.137.1:8765`、当前网络的网关，再扫描本机所在的 `/24` 网段（只访问 `/health`）。也可以「扫二维码」（扫电脑上显示的二维码）或手动输入地址；输入 `https://…` 会自动改成 `http://`。用系统相机扫电脑二维码时，也可以选择用这个 App 打开。
- **锁屏 / 切到后台继续播放**：开始播放后启动「媒体播放」类型的前台服务（通知栏和锁屏上有播放控制和「停止」），播放期间持有 CPU 唤醒锁和 Wi-Fi 锁（关闭 Wi-Fi 省电），页面进程保持高优先级，App 不会在后台暂停页面。第一次播放时会建议关闭本 App 的电池优化；华为 / 荣耀、小米、OPPO、vivo 等手机还需在系统的「应用启动管理 / 耗电管理」里允许 StereoBridge 后台活动。
- **只用 http**：App 允许明文 http（`usesCleartextTraffic` + `network_security_config`），不使用 https。连接电脑热点时，如果安卓认为这个热点「无法访问互联网」，App 会把自己的流量固定走这个 Wi-Fi，避免被系统改走移动数据。
- 返回键：播放时退到后台继续播放；没在播放时回到连接页（可以换电脑，或重新连接来刷新页面）。
- **歌名和封面**：通知栏、锁屏和小米的灵动岛会显示电脑上正在放的歌名、歌手和专辑封面（网易云、QQ 音乐、Apple Music、Spotify、浏览器等，凡是 Windows 音量浮窗里能看到歌名的播放器都行）。没有封面时显示你在连接页「选择图片」里选的图片，没选过就显示 StereoBridge 默认封面。歌名来自电脑端新增的只读地址 `/nowplaying`、`/nowplaying/art`（音频协议不变，浏览器页面不使用它），需要 `requirements.txt` 里新增的 `winrt-*` 包；没装这些包，或电脑上运行的是旧版 StereoBridge 时，App 照常播放，只是显示角色名。

要求 Android 7.0 以上（不支持只能运行鸿蒙原生应用的 HarmonyOS NEXT）。App 暂未在 Releases 提供，需要自己构建 debug APK：

```powershell
.\android\setup-android-tools.ps1     # 只需一次：下载 Android SDK（约 270 MB，来自 dl.google.com），会先请你接受 SDK 许可协议
.\android\build-android.ps1           # 生成 release\StereoBridge-Android-v<版本>-debug.apk
```

构建需要：

| 工具 | 说明 | 安装 |
|---|---|---|
| JDK 17–25 | 运行 Gradle 和安卓构建工具 | `winget install EclipseAdoptium.Temurin.21.JDK`（已装 Temurin 25 也可以）；脚本会自动在常见位置找，也可设 `JAVA_HOME` |
| Android SDK | 平台 android-36、build-tools 36.1.0、platform-tools | 运行 `setup-android-tools.ps1`，装到 `%LOCALAPPDATA%\Android\Sdk`（和 Android Studio 同一位置）；已装 Android Studio 的话也可以直接用它的 SDK |
| Gradle 9.9.3 | 构建系统 | 不用手动装：`android\gradlew.bat` 第一次构建时自动下载（约 140 MB），连同 Android Gradle 插件等依赖缓存在 `%USERPROFILE%\.gradle` |

不需要 Node、pnpm 或 Android Studio。构建产物放在 `%LOCALAPPDATA%\StereoBridge\android-build`，不写进仓库（避免 OneDrive 同步大量文件）；仓库路径含中文时，脚本会临时用 `subst` 映射一个盘符来构建。也可以用 Android Studio 直接打开 `android/` 文件夹。

安装：把 APK 传到手机（数据线、QQ / 微信文件传输等），在手机上打开并允许「安装未知来源应用」。debug APK 用的是本机自动生成的调试签名，换一台电脑构建的 APK 不能直接覆盖安装，需要先卸载旧的。

### 让 Windows 输出多声道

后置声道只来自 Windows 真正的多声道输出。运行 `--probe` 查看默认播放设备的声道数；如果只有 2 声道，在「声音设置 → 配置扬声器」中选择 4.0 / 5.1 / 7.1，或使用支持多声道的虚拟声卡，并把播放器的输出也设为多声道。详见 [使用手册](README-中文.md) 第一节。

## 工作原理

```
Windows 默认播放设备 ──WASAPI 回环──▶ 声道路由 (4/6/8 → FL FR SL SR FC · LFE 120 Hz 低通)
   ──▶ 增益斜坡 · 限幅 · 消咔哒 ──▶ 20 ms PCM 分包（帧号 + 电脑时钟）
   ──▶ WebSocket ──▶ 各设备浏览器：时钟对齐 · 共享缓冲 · 输出延迟补偿 ──▶ 喇叭
```

- 协议：48 kHz / 16-bit PCM，每包 960 帧；包头为 `uint32 帧序号 + float64 电脑时钟 ms`。
- 同步：每台设备多次测量与电脑的时钟偏差，按“这一帧应在何时从喇叭发出”来驱动播放头；偏差小于 8 ms 时缓慢修正，过大则直接跳到正确位置。
- 校准：依次在每个声道播放约 40 ms 的扫频“滴”声，用电脑麦克风录音，通过互相关算出各设备的实际到达时间差。

## 项目结构

```
server.py           音频捕获、HTTP/WebSocket 服务、自动缓冲、校准、命令行
surround.py         声道路由、分包、时钟映射、限幅/消咔哒、校准算法（纯 NumPy，可单测）
nowplaying.py       电脑上正在播放的歌（读 Windows 媒体控件）、同步歌词（LRCLIB）和节拍检测：设备上的歌词水波纹，以及安卓 App 读的 /nowplaying
qr.py               纯 Python 二维码编码（扫码加入，无额外依赖）
client/             前端源码（React + TypeScript + Vite）：设备页面、控制面板、房间布局；client/src-tauri 是 Windows 桌面客户端
web/                前端的构建产物（由 client/ 生成并随仓库提交，server.py 直接发给浏览器，运行时不需要 Node）
android/            安卓 App（设备端）：WebView 加载电脑上的设备页面，加前台服务保持后台播放；见方式四
tests/              单元测试与 Playwright 浏览器端到端测试
docs/redesign/      PRFAQ、PRD、设计方案、后端迭代与移动端方案
build-release.ps1   构建 Windows 发布包
```

## 开发与测试

```powershell
.\run-tests.ps1          # 单元测试（首次自动安装 pytest）
.\run-tests.ps1 -E2E     # 再加浏览器端到端测试（需要 playwright==1.58.0 与 Chromium）
.\build-release.ps1      # 运行测试并构建 release\StereoBridge-v<版本>-windows-x64.zip
.\build-release.ps1 -Desktop   # 同上，再构建桌面客户端的安装包（见方式三）
```

只有修改前端时才需要 Node（20 以上）和 pnpm：

```powershell
pnpm --dir client install    # 安装前端依赖
pnpm --dir client dev        # 开发服务器（http://localhost:5173，自动转发到本机 8765 端口上正在运行的 server.py）
pnpm --dir client build      # 类型检查并重新生成 web/；改了 client/ 之后先构建，再跑上面的测试
```

## 已知限制

- 仅支持 Windows（依赖 WASAPI 回环捕获）；电脑没有多声道输出时，后置声道没有声音。
- 网页在局域网 `http://` 下运行，因此使用在主线程计算声音的 `ScriptProcessorNode`，也无法使用屏幕常亮；页面播放时会自动暂停动画、加大缓冲来避免断音；iOS 锁屏后浏览器仍可能暂停播放。
- 同步是近似对齐（校准后通常为几毫秒到十几毫秒），整体有缓冲延迟，适合看电影、听音乐，不适合对延迟敏感的游戏。
- 不支持 Dolby Atmos：Windows 回环拿到的是已渲染好的扬声器声道，没有对象元数据。
- 没有配对码：同一网络里的任何设备都能连上、收听电脑的声音并打开控制面板，传输也没有加密。请只在电脑自己的热点或可信网络里使用，不要用在公共网络上。

更多细节见 [使用手册](README-中文.md) 与 [后端迭代与移动端方案](docs/redesign/04-后端迭代与移动端方案.md)。

## 历史版本

当前最新版是 **v4.4.1**，介绍见页首的[新版亮点](#v440-新版亮点)。以前各版本的介绍保留在这里，每个版本的完整说明在 [`docs/release-notes/`](docs/release-notes)。

### v4.3.0 · 全新界面与 Windows 桌面客户端

界面用 React + TypeScript 整个重写：浅色 / 深色外观跟随系统，宽屏是“房间布局 + 调节栏”的双栏控制台，手机上状态和主要操作固定在屏幕底部，字体随页面打包、完全离线；新增 Windows 桌面客户端（打开就是控制面板，自动启动音频服务，在「添加设备」里扫码加入）；电脑端的 20 ms 发包和对时改用高精度时钟（发包间隔偏差的中位数从 4.4 ms 降到 0.5 ms），只为已连接的设备打包，采集线程的 CPU 占用更低（开发机实测）。[完整说明](docs/release-notes/v4.3.0.md)

<p align="center"><img src="docs/images/v4.3-add-device.png" alt="v4.3.0 桌面客户端：控制面板上弹出「添加设备」，显示二维码、配对码和局域网地址" width="100%"></p>
<p align="center">v4.3.0 的桌面客户端：点「添加设备」，手机扫码就能加入</p>

<table>
<tr>
<td width="50%"><img src="docs/images/v4.3-room.png" alt="v4.3.0 控制面板：等距 3D 房间布局，右侧是总音量、共享播放缓冲、自动缓冲与自动校准"></td>
<td width="50%"><img src="docs/images/v4.3-channels.png" alt="v4.3.0 控制面板：六个声道各自的音量、补偿、静音与测试，上方提示电脑当前只输出立体声"></td>
</tr>
<tr>
<td align="center">房间布局，以及总音量、缓冲和自动校准</td>
<td align="center">六个声道各自的音量、补偿、静音与测试；电脑只输出立体声时如实提示</td>
</tr>
</table>

### v4.2.0 · 房间布局、前置立体声、不破音

赛博朋克界面与等距 3D 房间布局（设备按类型显示模型，拖动换声道，交换左右 / 定位 / 测试）；前置立体声 FL+FR；手机 / 平板稳定播放模式、输出缓冲自动加大、输出限幅永不削波、「喇叭最大音量」与试听；电脑端采集线程高优先级；设备诊断信息。[完整说明](docs/release-notes/v4.2.0.md)

<p align="center"><img src="docs/images/3.png" alt="控制面板的房间布局：设备按声道摆在等距 3D 客厅里，引线标出设备名" width="100%"></p>
<p align="center">控制面板：房间布局（拖动设备即可换声道）</p>

<table>
<tr>
<td width="62%"><img src="docs/images/1.png" alt="设备页面：在房间图上选择这台设备的位置"></td>
<td width="38%"><img src="docs/images/2.png" alt="电脑端控制台：配对码、扫码加入二维码与设备连接日志"></td>
</tr>
<tr>
<td align="center">设备页面：在房间图上选位置 → 开始</td>
<td align="center">电脑端：扫码加入与连接日志</td>
</tr>
</table>

### v4.1.0 · 低音炮 LFE 与中英双语

低音炮 LFE 角色（真实 LFE + 可选低音管理，120 Hz Linkwitz-Riley 低通，80 Hz 测试音）；网页中英双语（自动识别 + 手动切换），服务端消息与控制台双语；发布包附英文启动器 `Start.cmd` 与 `README-EN.txt`。[完整说明](docs/release-notes/v4.1.0.md)

### v4.0.0 · 真实多声道环绕声

真实 4/6/8 声道 → FL / FR / SL / SR；平板后置立体声（SL+SR）；控制面板（电平、状态、音量、静音、独立补偿）；共享缓冲、自动缓冲、麦克风自动校准；限幅与消咔哒；扫码加入。[完整说明](docs/release-notes/v4.0.0.md)

<p align="center"><img src="docs/images/ex.gif" alt="StereoBridge 控制面板演示：五个声道的电平、音量、补偿与状态实时变化" width="100%"></p>
<p align="center">早期版本的网页控制面板</p>

更早的 v0.x 以及逐版本的更新记录见[使用手册](README-中文.md)的“版本”一节。

## 许可证

[MIT](LICENSE) © 2026 pascal112711-max。依赖包（aiohttp、NumPy、SoundCard 等）遵守各自的许可证，发布包中附带其许可证文本。v4.2 及更早版本页面的背景图来自 [Lorem Picsum](https://picsum.photos)（Unsplash 许可）。
