# Builds build\win-<arch>\ClaudeSessionsDashboard.exe with the server files beside it.
# Counterpart of mac-app/build.sh. Usage: .\win-app\build.ps1 [-Arch arm64|x64]
param([ValidateSet("arm64", "x64")][string]$Arch = $(if ($env:PROCESSOR_ARCHITECTURE -eq "ARM64") { "arm64" } else { "x64" }))
$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$out = Join-Path $root "build\win-$Arch"

# A running copy locks its exe; quit it first, as build.sh does on the Mac.
Get-Process ClaudeSessionsDashboard -ErrorAction SilentlyContinue | Stop-Process -Force

dotnet publish (Join-Path $PSScriptRoot "ClaudeSessionsDashboard.csproj") -c Release -r "win-$Arch" -o $out --nologo
if ($LASTEXITCODE -ne 0) { throw "dotnet publish failed" }

# The app copies these to %LOCALAPPDATA%\Claude Sessions Dashboard\ on launch. A new server-side module goes here too.
$srv = Join-Path $out "server"
New-Item -ItemType Directory -Force $srv | Out-Null
Copy-Item (Join-Path $root "server.py"), (Join-Path $root "usage.py"), (Join-Path $root "index.html") $srv -Force
Copy-Item (Join-Path $root "demo") $srv -Recurse -Force
Copy-Item (Join-Path $root "mac-app\icon.png") $out -Force

Write-Host "Built $out\ClaudeSessionsDashboard.exe"
