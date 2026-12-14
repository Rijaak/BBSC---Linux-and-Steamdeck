#!/usr/bin/env bash
# Fills install.sh for a release and uploads it with setup.iss; the PC then compiles the setup.
# build-installers.sh <windows zip sha256>
set -euo pipefail
cd -- "$(dirname -- "$0")"
V=1.5.0.5.4
BASE=https://github.com/Rijaak/BBSC---Linux-and-Steamdeck/releases/download/v$V
WSHA=$1
LSHA=c5b96b5ddbd5839f105a39448e319776a7384259d4cd0da4d59511a3b9df9558
sed -e "s|@VERSION@|$V|g" -e "s|@BASE_URL@|$BASE|g" -e "s|@LINUX_FILE@|YharnamTogether-$V-linux.tar.gz|g" -e "s|@LINUX_SHA256@|$LSHA|g" \
    -e "s|@WINDOWS_FILE@|YharnamTogether-$V-windows-portable.zip|g" -e "s|@WINDOWS_SHA256@|$WSHA|g" install.sh > out/YharnamTogether-$V-install.sh
chmod +x out/YharnamTogether-$V-install.sh
bash -n out/YharnamTogether-$V-install.sh
sha256sum out/YharnamTogether-$V-install.sh | cut -d' ' -f1 > out/install.sha
python3 ~/kam/ps.py put out/YharnamTogether-$V-install.sh "C:\\bbwork\\share\\YharnamTogether-$V-install.sh" | tail -1
python3 ~/kam/ps.py put setup.iss 'C:\bbwork\setup.iss' | tail -1
python3 ~/kam/ps.py put 11-setup.ps1 'C:\bbwork\11-setup.ps1' | tail -1
