# Community build: the Windows package and the two installers

Unofficial. This folder holds what made the community build 1.5.0.5 for Windows and the installers
that let a player choose the system. Nothing here is used by the official release tools.

## The Windows package

`YharnamTogether-<version>-windows-portable.zip` is the port built from this branch (official 1.5.0
plus the fork's changes) with MSYS2 CLANG64, packaged by `packaging/windows/package.sh`, with these
taken unchanged from the official 1.5.0 portable zip: the server, the backend, the FSR 4 shaders, the
event hashes (`event-reference.json`) and NVIDIA's DLSS libraries. The DLSS bridge
(`bbport_dlss.dll`) is built here with MSVC so that the frame generation performance mode works.

`windows-build/` has the scripts as they ran on a fresh Windows Server 2022 PC, in order:
`1-tools.ps1` (MSYS2, Python), `2-source.ps1`, `9-vs.ps1` (MSVC Build Tools, Inno Setup),
`13-dlss.ps1`, `3-build.ps1`, `4-assemble.ps1`. They expect the work folder `C:\bbwork` and the
checkout in `C:\bb\src`.

## The installers

Each asks which system the install is for and fetches only that system's package from the release
page, checked against its SHA-256:

- `setup.iss` (Inno Setup 6.1 or newer): the Windows starter. **Windows**: downloads the package,
  unpacks it into the chosen folder, makes shortcuts and an uninstaller (saves in `user\` stay).
  **Linux / Steam Deck**: saves the Linux package and `install.sh` into a folder, to copy over.
  For scripts: `/SYSTEM=windows|linux`, `/SOURCE=<url>`.
- `install.sh`: the Linux starter. **Linux / Steam Deck**: downloads the package (or uses one lying
  beside the script) and unpacks it; an existing install is updated and `user/` stays.
  **Windows**: saves the Windows package into a folder. A window (kdialog or zenity) when there is
  a desktop, else the terminal. For scripts: `--system`, `--dir`, `--yes`, `--source`.

`build-installers.sh <windows zip sha256>` fills `install.sh` for a release; `11-setup.ps1` compiles
the setup with the hashes of the release's files.

Tested 2026-12-05: the setup silently on Windows Server 2022 (both systems, uninstall, a failed
download), `install.sh` on Linux (both systems, an update, a wrong checksum, a package beside the
script). Not seen by a person yet: the setup's pages and the kdialog/zenity windows.
