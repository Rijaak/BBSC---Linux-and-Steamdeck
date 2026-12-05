# The source: the fork's v1.5.0.5 from GitHub plus the Windows guard commit (a small bundle).
$ErrorActionPreference = 'Continue'
$log = 'C:\bbwork\logs\2-source.log'
function Say($t) { "$(Get-Date -Format HH:mm:ss) $t" | Add-Content $log }
Say 'start'
$env:MSYSTEM = 'CLANG64'; $env:CHERE_INVOKING = '1'
$bash = 'C:\msys64\usr\bin\bash.exe'
$script = @'
set -e
mkdir -p /c/bb && cd /c/bb
git config --global core.autocrlf false
git config --global core.longpaths true
if [ ! -d src/.git ]; then git clone --no-checkout https://github.com/Amanises-Yharnam-Together/BBSC-Yharnam-Together src; fi
cd src
git fetch origin --tags
git remote get-url fork >/dev/null 2>&1 || git remote add fork https://github.com/Rijaak/BBSC---Linux-and-Steamdeck
git fetch fork 'refs/tags/v1.5.0.5:refs/tags/v1.5.0.5'
git fetch /c/bbwork/yt1505-windows-official.bundle '+yt1505-windows-official:yt1505-windows-official'
git checkout -f yt1505-windows-official
git log --oneline -2
git submodule update --init --recursive bbport
git status --short | head
echo SOURCE-OK
'@
Set-Content C:\bbwork\2-source.sh $script -Encoding ascii
& $bash -lc "bash /c/bbwork/2-source.sh" *>> $log
if ($LASTEXITCODE -ne 0) { Say "FAILED: exit $LASTEXITCODE" } else { Say 'DONE' }
