# Runs the whole Windows build in order as one scheduled task: tools, source, the official package and
# the DLSS SDK, the build, the DLSS bridge, the release folder. Each step has its own log in
# C:\bbwork\logs; this one's is 0-all.log, its last line DONE or FAILED. 9-vs.ps1 (MSVC, Inno Setup)
# runs beside it as a task of its own and must be done before the DLSS bridge.
$ErrorActionPreference = 'Continue'; $ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = 'Tls12'
New-Item -ItemType Directory -Force C:\bbwork\logs, C:\bbwork\dl, C:\bbwork\official, C:\bbwork\sdk | Out-Null
$log = 'C:\bbwork\logs\0-all.log'
function Say($t) { "$(Get-Date -Format HH:mm:ss) $t" | Add-Content $log }
function Last($f) { if (Test-Path $f) { (Get-Content $f -Tail 1) } else { '' } }
function Step($name, $file) {
    Say "step $name"
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File "C:\bbwork\$file" | Out-Null
    $l = Last "C:\bbwork\logs\$name.log"
    if ($l -notmatch 'DONE') { Say "FAILED at $name : $l"; exit 1 }
}
Say 'start'
Step '1-tools' '1-tools.ps1'
Step '2-source' '2-source.ps1'
# The official 1.5.0 package (the server, backend, FSR 4 shaders, event hashes and NVIDIA's files come from it).
$zip = 'C:\bbwork\dl\official.zip'
if (-not (Test-Path 'C:\bbwork\official\Yharnam Together\BLauncher.exe')) {
    Invoke-WebRequest 'https://github.com/Amanises-Yharnam-Together/BBSC-Yharnam-Together/releases/download/v1.5.0/YharnamTogether-v1.5.0-portable.zip' -OutFile $zip -UseBasicParsing
    Say "official zip $((Get-Item $zip).Length) $((Get-FileHash $zip -Algorithm SHA256).Hash.ToLower())"
    Expand-Archive $zip C:\bbwork\official -Force
}
if (-not (Test-Path 'C:\bbwork\official\Yharnam Together\BLauncher.exe')) { Say ('FAILED: official package layout: ' + ((Get-ChildItem C:\bbwork\official | Select-Object -First 5 -ExpandProperty Name) -join ', ')); exit 1 }
# NVIDIA's DLSS SDK (headers and libraries for the bridge).
if (-not (Test-Path C:\bbwork\sdk\DLSS\include)) {
    & C:\msys64\usr\bin\bash.exe -lc 'git clone --depth 1 https://github.com/NVIDIA/DLSS /c/bbwork/sdk/DLSS && git -C /c/bbwork/sdk/DLSS log -1 --format=%H%n%s' *>> C:\bbwork\logs\dlss-sdk.log
}
if (-not (Test-Path C:\bbwork\sdk\DLSS\include)) { Say 'FAILED: DLSS SDK clone'; exit 1 }
Step '3-build' '3-build.ps1'
# The DLSS bridge needs MSVC: wait for 9-vs to finish (up to 90 minutes).
for ($i = 0; $i -lt 540 -and (Last 'C:\bbwork\logs\9-vs.log') -notmatch 'DONE'; $i++) { Start-Sleep 10 }
if ((Last 'C:\bbwork\logs\9-vs.log') -notmatch 'DONE') { Say 'FAILED: 9-vs did not finish'; exit 1 }
Step '13-dlss' '13-dlss.ps1'
Say 'step 4-assemble'
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\bbwork\4-assemble.ps1 *> C:\bbwork\logs\4-assemble.log
if ($LASTEXITCODE -ne 0) { Say "FAILED at 4-assemble (exit $LASTEXITCODE)"; exit 1 }
Say 'DONE'
