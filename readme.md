# SimpleLauncher

A lightweight cracked Minecraft launcher for Linux and Windows with CurseForge integration (Fabric, Forge, NeoForge, Quilt), Ely.by accounts, modpack import/export and resumable downloads.

**Version 1.16.6** · by XMM AI Corporation

## What's new in 1.16.6

- Brand-new interface: sidebar navigation, your games list, big Play button, glass-style dialogs
- Seven bundled Minecraft wallpapers used as backgrounds (rotating on the home screen, per-game on cards)
- On Linux the wallpapers are also installed for your desktop (Settings → Background)
- Sharper icons at every size

## Download

Grab the files from the [Releases](../../releases) page:

| Platform | File |
|---|---|
| Linux (Debian / Ubuntu / Mint) | `simplelauncher_1_16_6_all.deb` |
| Windows 10/11 (64-bit) | `SimpleLauncher-1_16_6-windows.exe` |

## Install

### Linux
```bash
cd ~/Downloads
sudo apt install ./simplelauncher_1_16_6_all.deb
simplelauncher
```
Updating works the same way: installing the new `.deb` over the old one keeps your games and accounts.
Uninstall: `sudo apt remove simplelauncher`

### Windows
Run `SimpleLauncher-1_16_6-windows.exe`. On the first run it needs internet to fetch a small Python runtime (skipped if Python is already installed). Chrome or Edge must be installed, because the launcher window uses it.

## Requirements

- Linux: Python 3.9+, GTK 3 and WebKit2GTK (installed automatically by apt)
- Windows: Chrome or Edge
- Java is downloaded by the launcher as needed

## Credits and legal

SimpleLauncher is an unofficial, fan-made project. It is **not** an official Minecraft product and is **not** approved by or associated with Mojang or Microsoft. made by xmmai corpration xmm-ai.com simplelauncher.xmm-ai.com

The bundled wallpapers are official Minecraft artwork. Minecraft and its artwork are trademarks and property of Mojang Studios / Microsoft. They are used here as provided by Mojang for download; see the [Minecraft Usage Guidelines](https://www.minecraft.net/usage-guidelines). If you redistribute this project, check that guideline page.

© XMM AI Corporation xmmai official site   https://xmm-ai.com    simplelauncher officiall site https://simplelauncher.xmm-ai.com
