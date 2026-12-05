# Build tools for the Windows build of BBSC: MSYS2 (CLANG64), a python.org Python for PyInstaller.
# Runs as a scheduled task; progress in C:\bbwork\logs\1-tools.log, the last line is DONE or FAILED.
$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'
New-Item -ItemType Directory -Force C:\bbwork\logs, C:\bbwork\dl | Out-Null
$log = 'C:\bbwork\logs\1-tools.log'
function Say($t) { "$(Get-Date -Format HH:mm:ss) $t" | Add-Content $log }
function Fail($t) { Say "FAILED: $t"; exit 1 }
Say 'start'
[Net.ServicePointManager]::SecurityProtocol = 'Tls12'
if (-not (Test-Path C:\msys64\usr\bin\bash.exe)) {
    $sfx = 'C:\bbwork\dl\msys2-base.sfx.exe'
    Invoke-WebRequest 'https://github.com/msys2/msys2-installer/releases/download/nightly-x86_64/msys2-base-x86_64-latest.sfx.exe' -OutFile $sfx -UseBasicParsing
    if (-not (Test-Path $sfx)) { Fail 'MSYS2 download' }
    Say "msys2 downloaded $((Get-Item $sfx).Length)"
    & $sfx -y -oC:\ | Out-Null
    if (-not (Test-Path C:\msys64\usr\bin\bash.exe)) { Fail 'MSYS2 extract' }
}
$env:MSYSTEM = 'CLANG64'; $env:CHERE_INVOKING = '1'
$bash = 'C:\msys64\usr\bin\bash.exe'
& $bash -lc 'true' *>> $log   # first run sets the profile up
& $bash -lc 'pacman -Syuu --noconfirm' *>> $log
& $bash -lc 'pacman -Syuu --noconfirm' *>> $log
Say 'msys2 updated'
$packages = 'git patch unzip zip mingw-w64-clang-x86_64-toolchain mingw-w64-clang-x86_64-cmake mingw-w64-clang-x86_64-ninja mingw-w64-clang-x86_64-pkgconf mingw-w64-clang-x86_64-python mingw-w64-clang-x86_64-vulkan-headers mingw-w64-clang-x86_64-vulkan-loader mingw-w64-clang-x86_64-vulkan-memory-allocator mingw-w64-clang-x86_64-glslang mingw-w64-clang-x86_64-sdl3 mingw-w64-clang-x86_64-fmt mingw-w64-clang-x86_64-boost mingw-w64-clang-x86_64-robin-map mingw-w64-clang-x86_64-xxhash mingw-w64-clang-x86_64-ffmpeg mingw-w64-clang-x86_64-zydis mingw-w64-clang-x86_64-spirv-tools mingw-w64-clang-x86_64-spirv-headers mingw-w64-clang-x86_64-spirv-cross mingw-w64-clang-x86_64-protobuf mingw-w64-clang-x86_64-openssl mingw-w64-clang-x86_64-zlib mingw-w64-clang-x86_64-nlohmann-json'
& $bash -lc "pacman -S --needed --noconfirm $packages" *>> $log
if ($LASTEXITCODE -ne 0) { Fail "pacman packages (exit $LASTEXITCODE)" }
& $bash -lc 'clang --version | head -1; cmake --version | head -1; ninja --version; git --version' *>> $log
if (-not (Test-Path C:\Python312\python.exe)) {
    $py = 'C:\bbwork\dl\python-3.12.10-amd64.exe'
    Invoke-WebRequest 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe' -OutFile $py -UseBasicParsing
    $p = Start-Process $py -ArgumentList '/quiet InstallAllUsers=1 TargetDir=C:\Python312 PrependPath=0 Include_test=0 Include_launcher=0' -Wait -PassThru
    if ($p.ExitCode -ne 0 -or -not (Test-Path C:\Python312\python.exe)) { Fail "Python install (exit $($p.ExitCode))" }
}
& C:\Python312\python.exe --version *>> $log
Say 'DONE'
