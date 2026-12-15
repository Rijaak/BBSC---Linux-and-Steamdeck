# Assembles the Windows release folder: the new build's package, the release's texts, and the
# unchanged parts of the official 1.5.0 package (server, backend, FSR 4 shaders, DLSS files, event hashes).
$ErrorActionPreference = 'Stop'
$o = 'C:\bbwork\official\Yharnam Together'; $s = 'C:\bb\src\bbport\out\stage\bbport-windows'; $src = 'C:\bb\src'
$out = 'C:\bbwork\release'; $r = "$out\Yharnam Together"
if (Test-Path $out) { Remove-Item -Recurse -Force $out }
New-Item -ItemType Directory -Force $r | Out-Null
robocopy $s $r /E /NFL /NDL /NJH /NJS /NP | Out-Null
function Copy-Crlf([string]$From, [string]$To) {
    $text = [IO.File]::ReadAllText($From) -replace "`r`n", "`n" -replace "`n", "`r`n"
    New-Item -ItemType Directory -Force (Split-Path -Parent $To) | Out-Null
    [IO.File]::WriteAllText($To, $text, (New-Object Text.UTF8Encoding $false))
}
$kit = "$src\tools\release\kit"
foreach ($file in Get-ChildItem -Recurse -File $kit) {
    $target = Join-Path $r $file.FullName.Substring($kit.Length + 1)
    if ($file.Extension -in '.txt', '.cfg') { Copy-Crlf $file.FullName $target }
    elseif ($file.Extension -notin '.bat', '.ps1') { New-Item -ItemType Directory -Force (Split-Path -Parent $target) | Out-Null; Copy-Item $file.FullName $target }
}
Copy-Item "$src\tools\re\party_boss_events.py" "$r\tools\" -Force
Copy-Item "$src\emulator\LICENSES\GPL-2.0-or-later.txt" "$r\licenses\" -Force
# From the official package, unchanged: the server, the backend, the FSR 4 shaders, the event hashes,
# the DLSS bridge with NVIDIA's files and their licences, portable.txt.
robocopy "$o\server" "$r\server" /E /NFL /NDL /NJH /NJS /NP | Out-Null
robocopy "$o\backend" "$r\backend" /E /NFL /NDL /NJH /NJS /NP | Out-Null
robocopy "$o\fsr4_shaders" "$r\fsr4_shaders" /E /NFL /NDL /NJH /NJS /NP | Out-Null
Copy-Item "$o\event-reference.json", "$o\portable.txt" $r -Force
Get-ChildItem "$o\bin" -File | Where-Object { $_.Name -match '^(bbport_dlss|nvngx_)' } | ForEach-Object {
    if (Test-Path "$r\bin\$($_.Name)") { "built here: bin\$($_.Name) (same bytes as official: $((Get-FileHash $_.FullName).Hash -eq (Get-FileHash "$r\bin\$($_.Name)").Hash))" }
    else { Copy-Item $_.FullName "$r\bin\" -Force; "kept from official: bin\$($_.Name)" } }
foreach ($l in 'bbport_dlss-LICENSE.txt', 'NVIDIA-DLSS-LICENSE.txt', 'Qt-GPL-3.0-only.txt', 'Qt-LGPL-3.0-only.txt') { if (Test-Path "$o\licenses\$l") { Copy-Item "$o\licenses\$l" "$r\licenses\" -Force } }
$commit = (& C:\msys64\usr\bin\git.exe -C $src rev-parse HEAD).Trim()
$version = @"
Yharnam Together: Bloodborne Seamless Co-op v1.5.0 (Windows, Bloodborne PC native port)
Community build 1.5.0.5.5 (Rijaak's Linux and Steam Deck fork, built for Windows; unofficial)
Commit: $commit
Built: $((Get-Date).ToUniversalTime().ToString('yyyy-MM-dd HH:mm')) UTC
Game: Bloodborne 1.09 (tested with CUSA03173)
Source: https://github.com/Rijaak/BBSC---Linux-and-Steamdeck
"@
[IO.File]::WriteAllText("$r\VERSION.txt", ($version -replace "`r`n", "`n" -replace "`n", "`r`n"), (New-Object Text.UTF8Encoding $false))
# What the official package has that this one lacks, and the other way round (top level and per folder counts).
$a = Get-ChildItem $o -Recurse -File | ForEach-Object { $_.FullName.Substring($o.Length + 1) }
$b = Get-ChildItem $r -Recurse -File | ForEach-Object { $_.FullName.Substring($r.Length + 1) }
$missing = $a | Where-Object { $b -notcontains $_ } | Where-Object { $_ -notmatch '^bin\\lib(absl|protobuf|utf8)|^_internal\\' }
"official files: $($a.Count), this package: $($b.Count)"
"in official but not here (besides versioned MSYS2 DLLs and _internal): $($missing.Count)"; $missing | Select-Object -First 40
"size: {0:N0} MB" -f ((Get-ChildItem $r -Recurse -File | Measure-Object Length -Sum).Sum / 1MB)
