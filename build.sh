#!/bin/sh
# Build SimpleLauncher 1.6.0. Needs: golang-go, binutils-mingw-w64-x86-64, zip, dpkg-deb.
set -e
cd "$(dirname "$0")"
# Linux .deb
dpkg-deb --root-owner-group -Zxz --build linux-deb simplelauncher_1.6.0_all.deb
# Windows .exe (small starter that embeds the launcher and fetches Python on first start)
(cd linux-deb/usr/lib/simplelauncher && zip -q -r -9 ../../../../windows/payload.zip launcher.py ui)
cd windows
x86_64-w64-mingw32-windres -O coff --preprocessor=/bin/cat app.rc rsrc_windows_amd64.syso
CGO_ENABLED=0 GOOS=windows GOARCH=amd64 go build -trimpath -ldflags "-s -w -H windowsgui" -o ../SimpleLauncher-1.6.0-windows.exe .
