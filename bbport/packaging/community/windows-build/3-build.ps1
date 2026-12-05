# Builds the port (bbport\build.sh) and packages it (packaging\windows\package.sh) in MSYS2 CLANG64.
# Log: C:\bbwork\logs\3-build.log; the last line is DONE or FAILED.
$ErrorActionPreference = 'Continue'
$log = 'C:\bbwork\logs\3-build.log'
function Say($t) { "$(Get-Date -Format HH:mm:ss) $t" | Add-Content $log }
Say 'start'
$env:MSYSTEM = 'CLANG64'; $env:CHERE_INVOKING = '1'
$env:WINPYTHON = '/c/Python312/python.exe'
$env:BB_RELEASE_VERSION = '1.5.0'
$env:BB_PRODUCTION = '1'
$bash = 'C:\msys64\usr\bin\bash.exe'
& $bash -lc "cd /c/bb/src/bbport && bash build.sh" *>> $log
if ($LASTEXITCODE -ne 0) { Say "FAILED: build.sh exit $LASTEXITCODE"; exit 1 }
Say 'built'
& $bash -lc "cd /c/bb/src/bbport && ls -la out/*.exe && bash packaging/windows/package.sh" *>> $log
if ($LASTEXITCODE -ne 0) { Say "FAILED: package.sh exit $LASTEXITCODE"; exit 1 }
Say 'DONE'
