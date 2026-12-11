$log='C:\bbwork\logs\9-vs.log'; "start $(Get-Date -Format HH:mm:ss)" | Set-Content $log -Encoding utf8
$ProgressPreference='SilentlyContinue'; [Net.ServicePointManager]::SecurityProtocol='Tls12'
function Say($t) { "$(Get-Date -Format HH:mm:ss) $t" | Add-Content $log -Encoding utf8 }
$inno='C:\bbwork\dl\innosetup.exe'
if (-not (Test-Path 'C:\Program Files (x86)\Inno Setup 6\ISCC.exe')) {
    Invoke-WebRequest 'https://files.jrsoftware.org/is/6/innosetup-6.4.3.exe' -OutFile $inno -UseBasicParsing
    $p = Start-Process $inno -ArgumentList '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /ALLUSERS' -Wait -PassThru
    Say "inno exit $($p.ExitCode) $(Test-Path 'C:\Program Files (x86)\Inno Setup 6\ISCC.exe')"
}
$vs='C:\bbwork\dl\vs_BuildTools.exe'
if (-not (Test-Path 'C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe') -or -not (& 'C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe' -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath)) {
    Invoke-WebRequest 'https://aka.ms/vs/17/release/vs_BuildTools.exe' -OutFile $vs -UseBasicParsing
    Say "vs bootstrapper $((Get-Item $vs).Length)"
    $p = Start-Process $vs -ArgumentList '--quiet --wait --norestart --nocache --add Microsoft.VisualStudio.Workload.VCTools --add Microsoft.VisualStudio.Component.VC.Tools.x86.x64 --add Microsoft.VisualStudio.Component.Windows11SDK.22621 --add Microsoft.VisualStudio.Component.VC.CMake.Project' -Wait -PassThru
    Say "vs exit $($p.ExitCode)"
}
Say ("vs path: " + (& 'C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe' -products * -property installationPath))
Say 'DONE'
