<div align="center">

<img src="docs/assets/icon.svg" width="128" height="128" alt="Shizuka icon" />

# Shizuka for Galaxy S26 Ultra

**aptX Adaptive on the Samsung Galaxy S26 Ultra, as a KernelSU module**

<img alt="Device: Galaxy S26 Ultra" src="https://img.shields.io/badge/Device-Galaxy%20S26%20Ultra-6A3DF0?style=for-the-badge&logo=samsung&logoColor=white" />
<img alt="Codec: aptX Adaptive 96 kHz / 24-bit" src="https://img.shields.io/badge/Codec-aptX%20Adaptive%2096%20kHz%20%2F%2024--bit-18B6E8?style=for-the-badge&logo=bluetooth&logoColor=white" />
<img alt="Root: KernelSU" src="https://img.shields.io/badge/Root-KernelSU-2B1C7A?style=for-the-badge" />
<img alt="License: GPL-2.0" src="https://img.shields.io/badge/License-GPL--2.0-4F46E5?style=for-the-badge" />

</div>

> [!TIP]
> **Quick install:** plug in your phone and run `install.bat` (Windows), `install.command` (macOS) or `./install.sh` (Linux). Then KernelSU → Shizuka → **Action** → **Activate aptX Adaptive** → **It works — keep it active**. Details in [Install](#-install-plug-in-your-phone).

aptX Adaptive on the Samsung Galaxy S26 Ultra (SM-S948U1, firmware S948U1UEU5BZJA) through a KernelSU module. This fork ports [EmilyTsum/Shizuka](https://github.com/EmilyTsum/Shizuka), originally written for the Galaxy S25 (SM-S931Z DZIF), to the S26 Ultra. It was adapted with help from Claude Opus 5.5 and tested on a DFRoot-jailbroken S26 Ultra: aptX Adaptive plays at 96 kHz/24-bit HQ through hardware offload. Porting notes: [docs/S26-ULTRA-MAPPING.md](docs/S26-ULTRA-MAPPING.md).

Bluetooth extensions with shared Android settings/status tools and explicit, verified native device backends. Codec selection, sample rate, bit depth, preferred transport and device permissions follow Android's Bluetooth state. The module no longer replays a private 48 kHz/HQ preference when devices connect.

Native backends are tied to exact stock hashes. Supported: **SM-S948U1 / S948U1UEU5BZJA (Galaxy S26 Ultra)**, the default, and the original **SM-S931Z / S931ZSCU1DZIF (Galaxy S25)**. On the S26 Ultra, QHS for aptX Lossless is ported (see below); private aptX LL and the DSP diagnostics/TTP experiments are not; the sections below that mention DZIF apply to the S25 only. Portable Android tools can be built without Samsung binaries; native support for another phone requires a reviewed backend. See [porting](docs/PORTING.md).

## ⚙️ Settings

<p align="center"><img src="docs/assets/app-home.jpg" width="300" alt="Shizuka settings app home screen" /></p>

KernelSU **Action opens the native Shizuka settings app**, built with [OneUIProject](https://github.com/OneUIProject/oneui-design). The English interface shows Android playback selection, additional TTP requests, DSP observations, and opt-in diagnostic capture/export. See [the app guide](docs/NATIVE-SETTINGS.md).

The app and external callers share one-shot Android preferences through `playback.sh`, typed tuning through `config.sh`, and `status.sh` / `diagnostics.sh`. Opening the app does not restart Bluetooth or install a DSP experiment. Module activation is an explicit operation through `apply.sh`. Optional extension settings live in `/data/adb/shizuka/config.conf`.

Lossless selection is separate from the observed encoder state and receiver bit-perfect playback. DSP capture is opt-in and expires; old captures are available as history, not live status. Additional TTP requests are **saved only** on DZIF: the DSP rejects modified encoder signatures. `config.sh tuning availability` exposes this limitation. Existing playback modes continue to use the stock signed DSP.

The optional, offline [Adaptive HQ/Lossless and Adaptive LL TTP experiment](docs/TTP-TRIAL.md) has independent integer increments (HQ/Lossless 0..150 ms, Adaptive LL 0..100 ms; step 1). Typed controls and device/provider contexts share one definition catalog; exact-image DSP implementations are separate backends. The included implementation targets the verified DZIF image. It is excluded from normal module payloads and has no automatic device activation; the device loader rejected the modified candidates before execution. Offline instruction results do not establish runtime support.

## 📲 Install: plug in your phone

1. Download this project (Code → Download ZIP, or `git clone`) and unzip it.
2. On the phone: Developer options → USB debugging on. In KernelSU → Superuser, allow **Shell**.
3. Plug the phone in and run **`install.bat`** (Windows), **`install.command`** (macOS: double-click it) or **`./install.sh`** (Linux). Accept the USB debugging prompt and the root prompt on the phone.

The installer:
- finds the phone over adb (it downloads platform-tools if adb is missing) and checks KernelSU root;
- works out which supported firmware the phone runs by hashing the stock Bluetooth files each profile expects. Any other firmware stops here with a list of the files that differ;
- if Shizuka is active, offers to restore stock first, because building needs the untouched files;
- copies those stock files into `inputs/<profile>/` (git-ignored, never published);
- builds and verifies the module on Linux. On Windows this runs inside WSL; if WSL is missing it tells you to run `wsl --install -d Ubuntu` once. On macOS it runs in a Linux container: Docker Desktop or OrbStack if you have one, otherwise it offers to install [Colima](https://github.com/abiosoft/colima) and the docker CLI with Homebrew (Apple Silicon uses Rosetta for Google's x86_64-only Android build tools). Keep the project folder inside your home folder so the container can see it. The first run downloads a pinned, checksum-verified toolchain (JDK 17, Android SDK 35, NDK 26.1, apktool 3.0.3, about 3 GB) into a user cache folder. Later runs reuse it;
- installs the ZIP with `ksud module install` and offers to reboot.

After the reboot, open KernelSU → Modules → Shizuka → **Action**, tap **Activate aptX Adaptive**, play something, then tap **It works — keep it active**.

**NeoZygisk / Zygisk Next:** these start apps from saved mount namespaces, so a mount made in zygote after boot never reaches Bluetooth. Activation also mounts the payload into those saved namespaces (held by `zygiskd`) and removes it again after Bluetooth has loaded, exactly like the zygote mount. Rollback cleans both.

Options: `--yes` (no questions), `--no-install` (build only), `--zip FILE` (install a ZIP you already built), `--serial ID`.

`tools/make_release.py` can still turn a build into a delta-only `-release.zip` that contains no Samsung files, for sharing with someone on the same firmware.

## 🎧 aptX Lossless (S26 Ultra)

Real aptX Lossless needs the Bluetooth chip's high-speed mode (QHS), which is off on the stock S26 Ultra. In the Shizuka app, tap **aptX Lossless** to turn it on: the module overlays two settings in the chip's configuration file (`gngbtnv20.b3f`, setting 161 byte 0 → `03`, setting 162 byte 0 → `01`, the same two settings the S25 backend enables). Nothing is written to the phone's firmware; rollback or a reboot restores the stock file.

Use a Snapdragon Sound headset with aptX Lossless. Lossless only runs at 44.1 kHz: turning the switch on also selects **aptX Lossless** on the connected headset, and **Play in aptX Lossless** does it again after the headset reconnects (it may come back at 96 kHz Adaptive). It steps up to Lossless after about 30 seconds of music. Tested with a Sennheiser MOMENTUM 5: Smart Control Plus showed **Lossless** with the setting on and **Adaptive** with it off. The phone's feature report does not change on this chip, so the module cannot confirm it by itself; check your headset's app.

## 🛠️ Build

The manual build needs Linux (the offline checks use Linux-only APIs); the installer handles Windows and macOS through WSL or a container. Requirements: Python 3.10+, a host C++17 compiler, JDK 17+ with JNI headers, Android SDK platform 35/build-tools 35.0.0, and NDK 26.1.10909125. The Samsung APK backend also requires apktool 3.0.3. The companion app uses Gradle 8.10.2, AGP 8.7.3, and pinned OneUIProject Maven dependencies (JDK 17).

Place unmodified stock files listed in [the device profile](profiles/samsung-sm-s948u1-bzja/profile.json) in `inputs/` (`tools/pull_stock_inputs.ps1` or the installer collects them). For the S25, set `SHIZUKA_PROFILE=samsung-sm-s931z-dzif`. Proprietary APKs/libraries are excluded from this repository.

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
# Set JAVA_HOME, ANDROID_SDK_ROOT and SHIZUKA_NDK_BIN.
# SHIZUKA_NDK_BIN is the NDK toolchains/llvm/prebuilt/<host>/bin directory.
python tools/build_all.py
```

Output: `dist/Shizuka-samsung-sm-s948u1-bzja-0.10.1-s26.zip`. Install through KernelSU, then use Action to open settings. Explicit activation of unverified native payloads starts a 15-minute trial with automatic rollback. Manual restoration:

```sh
su -c 'sh /data/adb/modules/s25_aptx_adaptive/control.sh rollback'
```

The installed module ID remains `s25_aptx_adaptive` for upgrade compatibility.

To build **only portable Android settings/status tools**, without stock files, apktool, NDK or a native device profile:

```sh
python tools/build_android.py --helpers-only
```

This produces `build/android-tools/`, a command-line tool bundle for Android 14+ with KernelSU root. It is not an installation ZIP. It provides `config.sh device active get` and `status.sh`; vendor controller extensions require a verified native backend.

Build selection uses `SHIZUKA_PROFILE`, `SHIZUKA_INPUTS` and `SHIZUKA_NDK_BIN`. Existing `S25_BASE_BIN`, `S25_NDK_BIN`, `S25_BUILD_TOOLS`, `S25_RATE`, `S25_MODE` and `S25_R2` variables remain accepted as compatibility aliases. New `SHIZUKA_*` variables take precedence. Details: [PORTING.md](docs/PORTING.md).

## ✅ Checks

```sh
python tools/verify_policies.py --android-jar "$ANDROID_SDK_ROOT/platforms/android-35/android.jar"
python tools/verify_offline.py --host-only
python tests/module_lifecycle_test.py
python tests/device_profiles_test.py
node tests/status_webui_test.cjs
```

The full offline command also rebuilds native artifacts and runs the ARM64 dispatch emulator. Packaging requires its build-bound integration result as well as host evidence; `--host-only` alone cannot make a native module packageable. Failed rebuild/verification attempts invalidate previous success records. Packaging also rejects stale source/test evidence, mismatched profiles, changed outputs, and inherited runtime state/audio proofs. Host checks do not establish device/reboot/audio correctness. See [MODULE.md](docs/MODULE.md) for recovery behavior.

GPL-2.0-only; this covers repository code and modifications, not proprietary stock inputs.
<img width="25%" alt="Screenshot_20261124_134527_KernelSU" src="https://github.com/user-attachments/assets/49612d83-660a-4354-80c9-21214f7279cb" />
<img width="25%" alt="Screenshot_20261124_134224_KernelSU" src="https://github.com/user-attachments/assets/4607a62b-522a-43a6-a89d-a909b3f435b6" />
<img width="25%" alt="Screenshot_20261124_134211_SmartControlPlus" src="https://github.com/user-attachments/assets/7dc7edba-d62c-4cd3-a3d2-0217da938169" />
