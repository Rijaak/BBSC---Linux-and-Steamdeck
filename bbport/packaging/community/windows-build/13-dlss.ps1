$log='C:\bbwork\logs\13-dlss.log'; "start $(Get-Date -Format HH:mm:ss)" | Set-Content $log -Encoding utf8
$env:MSYSTEM='CLANG64'; $env:DLSS_SDK_ROOT='C:/bbwork/sdk/DLSS'
& C:\msys64\usr\bin\bash.exe -lc "cd /c/bb/src/bbport && bash packaging/windows/build_dlss.sh" 2>&1 | ForEach-Object { "$_" } | Out-File $log -Append -Encoding utf8
"exit $LASTEXITCODE" | Out-File $log -Append -Encoding utf8
Get-ChildItem C:\bb\src\bbport\out\*dlss*.dll -ErrorAction SilentlyContinue | ForEach-Object { "{0} {1} {2}" -f $_.Name, $_.Length, $_.VersionInfo.ProductVersion } | Out-File $log -Append -Encoding utf8
"DONE" | Out-File $log -Append -Encoding utf8
