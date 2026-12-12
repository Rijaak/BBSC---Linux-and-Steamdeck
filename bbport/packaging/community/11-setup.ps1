# Compiles the Windows starter from the files in C:\bbwork\share (their hashes go into it).
$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'; [Net.ServicePointManager]::SecurityProtocol='Tls12'
$V='1.5.0.5.2'; $share='C:\bbwork\share'
$lin="YharnamTogether-$V-linux.tar.gz"; $win="YharnamTogether-$V-windows-portable.zip"; $ish="YharnamTogether-$V-install.sh"
function Sha($f) { (Get-FileHash "$share\$f" -Algorithm SHA256).Hash.ToLower() }
# The Linux package is not on the release page yet when this runs: its checksum as built.
$ls='95f042fcc15cda9c27ccdc2a9c9aec788071fb24e8a035b8c3c0587d575641e3'; $ws=Sha $win; $is=Sha $ish
"linux $ls"; "windows $ws"; "install.sh $is"
$base="https://github.com/Rijaak/BBSC---Linux-and-Steamdeck/releases/download/v$V"
& 'C:\Program Files (x86)\Inno Setup 6\ISCC.exe' /Qp "/DAppVersion=$V" "/DBaseUrl=$base" "/DWindowsFile=$win" "/DWindowsSha=$ws" "/DLinuxFile=$lin" "/DLinuxSha=$ls" "/DInstallShFile=$ish" "/DInstallShSha=$is" "/DIconFile=C:\bb\src\bbport\launcher\bloodborne.ico" "/DOutputDir=$share" C:\bbwork\setup.iss 2>&1 | ForEach-Object { "$_" }
"iscc exit $LASTEXITCODE"
Get-Item "$share\YharnamTogether-$V-setup.exe" | ForEach-Object { "{0} {1:N1} MB" -f $_.Name, ($_.Length/1MB) }
