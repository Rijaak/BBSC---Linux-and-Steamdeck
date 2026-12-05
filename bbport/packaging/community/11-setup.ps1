# Compiles the Windows starter from the files in C:\bbwork\share (their hashes go into it).
$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'; [Net.ServicePointManager]::SecurityProtocol='Tls12'
$V='1.5.0.5'; $share='C:\bbwork\share'
$lin="YharnamTogether-$V-linux.tar.gz"; $win="YharnamTogether-$V-windows-portable.zip"; $ish="YharnamTogether-$V-install.sh"
if (-not (Test-Path "$share\$lin")) { Invoke-WebRequest "https://github.com/Rijaak/BBSC---Linux-and-Steamdeck/releases/download/v$V/$lin" -OutFile "$share\$lin" -UseBasicParsing }
function Sha($f) { (Get-FileHash "$share\$f" -Algorithm SHA256).Hash.ToLower() }
$ls=Sha $lin; $ws=Sha $win; $is=Sha $ish
if ($ls -ne '7af3109632faab60e351d2e6b7a7ec83b8ec29c45254457d84cd93a874926059') { throw "the Linux package from the release page has another checksum: $ls" }
"linux $ls"; "windows $ws"; "install.sh $is"
$base="https://github.com/Rijaak/BBSC---Linux-and-Steamdeck/releases/download/v$V"
& 'C:\Program Files (x86)\Inno Setup 6\ISCC.exe' /Qp "/DAppVersion=$V" "/DBaseUrl=$base" "/DWindowsFile=$win" "/DWindowsSha=$ws" "/DLinuxFile=$lin" "/DLinuxSha=$ls" "/DInstallShFile=$ish" "/DInstallShSha=$is" "/DIconFile=C:\bb\src\bbport\launcher\bloodborne.ico" "/DOutputDir=$share" C:\bbwork\setup.iss 2>&1 | ForEach-Object { "$_" }
"iscc exit $LASTEXITCODE"
Get-Item "$share\YharnamTogether-$V-setup.exe" | ForEach-Object { "{0} {1:N1} MB" -f $_.Name, ($_.Length/1MB) }
