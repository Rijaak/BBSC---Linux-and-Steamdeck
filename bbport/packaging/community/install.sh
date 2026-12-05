#!/usr/bin/env bash
# Yharnam Together (community build @VERSION@): installer for Linux and Steam Deck.
#
# Asks which system the install is for and fetches only that package from the release page:
#   Linux / Steam Deck (the default here): downloads the Linux package and unpacks it.
#   Windows: downloads the Windows package into a folder, to carry to a Windows PC.
# A package file lying beside this script is used as it is (no download).
#
#   bash install.sh [--system linux|windows] [--dir FOLDER] [--yes] [--source URL-or-folder]
#
# Unofficial community build. No game files are included: you need your own copy of Bloodborne.
set -euo pipefail

VERSION='@VERSION@'
BASE_URL='@BASE_URL@'
LINUX_FILE='@LINUX_FILE@'
LINUX_SHA256='@LINUX_SHA256@'
WINDOWS_FILE='@WINDOWS_FILE@'
WINDOWS_SHA256='@WINDOWS_SHA256@'
NAME='Yharnam Together'

system='' dir='' yes='' source=''
while (($#)); do
    case $1 in
        --system) system=${2:?--system needs linux or windows}; shift 2 ;;
        --dir) dir=${2:?--dir needs a folder}; shift 2 ;;
        --source) source=${2:?--source needs a URL or a folder}; shift 2 ;;
        --yes | -y) yes=1; shift ;;
        -h | --help) sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "Unknown option: $1 (see --help)" >&2; exit 2 ;;
    esac
done
here=$(cd -- "$(dirname -- "$0")" && pwd)

# A window when there is a desktop to show one on (a Steam Deck has both tools), else the terminal.
ui=text
if [[ -z $yes && ( -n ${DISPLAY:-} || -n ${WAYLAND_DISPLAY:-} ) ]]; then
    if command -v kdialog >/dev/null; then ui=kdialog; elif command -v zenity >/dev/null; then ui=zenity; fi
fi
say() {
    case $ui in
        kdialog) kdialog --title "$NAME" --msgbox "$1" ;;
        zenity) zenity --info --title "$NAME" --width 520 --text "$1" ;;
        *) printf '\n%s\n' "$1" ;;
    esac
}
fail() {
    case $ui in
        kdialog) kdialog --title "$NAME" --error "$1" ;;
        zenity) zenity --error --title "$NAME" --width 520 --text "$1" ;;
    esac
    printf 'Error: %s\n' "$1" >&2
    exit 1
}

# 1. Which system.
if [[ -z $system ]]; then
    if [[ -n $yes ]]; then
        system=linux
    else
        question="Which system is this install for? (community build $VERSION)"
        case $ui in
            kdialog) system=$(kdialog --title "$NAME" --radiolist "$question" \
                         linux 'Linux or Steam Deck (this computer)' on \
                         windows 'Windows (download the Windows package to carry to a PC)' off) || exit 0 ;;
            zenity) system=$(zenity --list --radiolist --title "$NAME" --width 620 --height 260 --text "$question" \
                        --column '' --column 'id' --column 'System' --hide-column 2 --print-column 2 \
                        TRUE linux 'Linux or Steam Deck (this computer)' \
                        FALSE windows 'Windows (download the Windows package to carry to a PC)') || exit 0 ;;
            *) printf '%s\n  1) Linux or Steam Deck (this computer)\n  2) Windows (download the Windows package to carry to a PC)\n' "$question"
               read -r -p 'Choose 1 or 2 [1]: ' answer
               case ${answer:-1} in 1) system=linux ;; 2) system=windows ;; *) fail "Not a choice: $answer" ;; esac ;;
        esac
    fi
fi
case $system in
    linux) file=$LINUX_FILE sha=$LINUX_SHA256 default_dir="$HOME/Games/$NAME" ;;
    windows) file=$WINDOWS_FILE sha=$WINDOWS_SHA256 default_dir="$HOME/Downloads" ;;
    *) fail "--system is linux or windows, not '$system'" ;;
esac

# 2. Where to.
if [[ -z $dir ]]; then
    if [[ -n $yes ]]; then
        dir=$default_dir
    else
        case $system in
            linux) prompt="Folder to install into (an existing install there is updated; saves and settings stay)" ;;
            *) prompt="Folder to save the Windows package in" ;;
        esac
        case $ui in
            kdialog) dir=$(kdialog --title "$NAME" --inputbox "$prompt" "$default_dir") || exit 0 ;;
            zenity) dir=$(zenity --entry --title "$NAME" --width 620 --text "$prompt" --entry-text "$default_dir") || exit 0 ;;
            *) read -r -p "$prompt [$default_dir]: " dir ;;
        esac
        dir=${dir:-$default_dir}
    fi
fi
dir=${dir/#\~/$HOME}
mkdir -p -- "$dir" || fail "Cannot make the folder $dir"
[[ -w $dir ]] || fail "Cannot write to $dir"

check() { # check FILE: true when its SHA-256 is the release's
    [[ $(sha256sum -- "$1" | cut -d' ' -f1) == "$sha" ]]
}

# 3. The package: beside this script, already in the folder, or from the release page.
package=''
for candidate in "$here/$file" "$dir/$file"; do
    if [[ -f $candidate ]] && check "$candidate"; then package=$candidate; break; fi
done
if [[ -z $package ]]; then
    source=${source:-$BASE_URL}
    work=$dir
    [[ $system == linux ]] && work=$(mktemp -d)
    package=$work/$file
    if [[ -d $source ]]; then
        cp -- "$source/$file" "$package" || fail "No $file in $source"
    else
        echo "Downloading $file ..."
        if command -v curl >/dev/null; then
            curl -fL --retry 3 -o "$package.part" "$source/$file" || fail "The download failed: $source/$file"
        elif command -v wget >/dev/null; then
            wget -O "$package.part" "$source/$file" || fail "The download failed: $source/$file"
        else
            fail 'Neither curl nor wget is installed.'
        fi
        mv -f -- "$package.part" "$package"
    fi
    check "$package" || { rm -f -- "$package"; fail "$file does not match its checksum (deleted). Try again."; }
fi

# 4. Install.
if [[ $system == windows ]]; then
    [[ $package == "$dir/$file" ]] || cp -- "$package" "$dir/"
    say "The Windows package is in:
$dir/$file

Copy it to a Windows PC, unpack it there and run BLauncher.exe."
    exit 0
fi

if [[ -x $dir/bin/bb-probe ]] && pgrep -f "$dir/bin/[b]b-probe" >/dev/null 2>&1; then
    fail "The game is running from $dir. Close it and BLauncher first, then run this again."
fi
was=''
[[ -f $dir/VERSION.txt ]] && was=$(sed -n '2p' "$dir/VERSION.txt")
tar -xzf "$package" --strip-components=1 -C "$dir" || fail "Could not unpack $file into $dir"
[[ -x $dir/BLauncher ]] || fail "The package did not unpack as expected: no BLauncher in $dir"
[[ ${work:-} == /tmp/* ]] && rm -rf -- "$work"

say "Installed in:
$dir
$(sed -n '2p' "$dir/VERSION.txt" 2>/dev/null)${was:+ (was: $was)}

Start it with ./BLauncher in that folder.
Steam Deck Game Mode: in Steam, Games > Add a Non-Steam Game, choose run-game.sh (file type All Files). No compatibility tool.
README-Linux.txt in the folder has the Steam Deck settings."
