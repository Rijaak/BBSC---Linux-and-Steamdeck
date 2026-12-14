# Compiles the Windows starter from the files in C:\bbwork\share (their hashes go into it).
$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'; [Net.ServicePointManager]::SecurityProtocol='Tls12'
$V='1.5.0.5.4'; $share='C:\bbwork\share'
$lin="YharnamTogether-$V-linux.tar.gz"; $win="YharnamTogether-$V-windows-portable.zip"; $ish="YharnamTogether-$V-install.sh"
function Sha($f) { (Get-FileHash "$share\$f" -Algorithm SHA256).Hash.ToLower() }
# The Linux package is not on the release page yet when this runs: its checksum as built.
$ls='ce9ca8d2c0efbfc82e44259aa22322c895c7a758641a2b66f5fb67c321b7a7f0'; $ws=Sha $win; $is=Sha $ish
"linux $ls"; "windows $ws"; "install.sh $is"
$base="https://github.com/Rijaak/BBSC---Linux-and-Steamdeck/releases/download/v$V"
& 'C:\Program Files (x86)\Inno Setup 6\ISCC.exe' /Qp "/DAppVersion=$V" "/DBaseUrl=$base" "/DWindowsFile=$win" "/DWindowsSha=$ws" "/DLinuxFile=$lin" "/DLinuxSha=$ls" "/DInstallShFile=$ish" "/DInstallShSha=$is" "/DIconFile=C:\bb\src\bbport\launcher\bloodborne.ico" "/DOutputDir=$share" C:\bbwork\setup.iss 2>&1 | ForEach-Object { "$_" }
"iscc exit $LASTEXITCODE"
Get-Item "$share\YharnamTogether-$V-setup.exe" | ForEach-Object { "{0} {1:N1} MB" -f $_.Name, ($_.Length/1MB) }
