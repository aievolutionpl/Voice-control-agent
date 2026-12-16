<#
.SYNOPSIS
One-command installer for Voice-control-agent on Windows 10/11.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File scripts/install.ps1
powershell -ExecutionPolicy Bypass -File scripts/install.ps1 -Voice -Shortcut -Launch
#>
[CmdletBinding()]
param(
    [switch]$Voice,
    [switch]$Shortcut,
    [switch]$Launch,
    [switch]$Doctor,
    [switch]$Help
)

$ErrorActionPreference = "Stop"
if ($Help) {
    Get-Help $MyInvocation.MyCommand.Path -Detailed
    exit 0
}

$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $Root
$Venv = Join-Path $Root ".venv"
$VenvPython = Join-Path $Venv "Scripts\python.exe"
$VenvPythonW = Join-Path $Venv "Scripts\pythonw.exe"

function Step($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }
function Fail($msg) { Write-Error $msg; exit 1 }

function Find-Python {
    foreach ($cmd in @("py -3.12", "py -3.11", "py -3", "python3", "python")) {
        try {
            $parts = $cmd.Split(" ")
            $exe = $parts[0]
            $extra = if ($parts.Length -gt 1) { $parts[1] } else { $null }
            $ok = if ($extra) {
                & $exe $extra -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" 2>$null
            } else {
                & $exe -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" 2>$null
            }
            if ($LASTEXITCODE -eq 0) {
                return @{ Exe = $exe; Extra = $extra }
            }
        } catch {}
    }
    return $null
}

Step "Setting up Python virtual environment (.venv)"
$uv = Get-Command uv -ErrorAction SilentlyContinue
$needsVenv = -not (Test-Path $VenvPython)
if (-not $needsVenv) {
    & $VenvPython -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" 2>$null
    if ($LASTEXITCODE -ne 0) {
        Remove-Item -Recurse -Force $Venv
        $needsVenv = $true
    }
}

if ($needsVenv) {
    if ($uv) {
        & $uv.Source venv --quiet --python ">=3.11" $Venv
    } else {
        $py = Find-Python
        if (-not $py) {
            Fail "Python 3.11+ is required. Install uv (https://docs.astral.sh/uv/) or Python 3.12 from python.org / winget install Python.Python.3.12"
        }
        if ($py.Extra) {
            & $py.Exe $py.Extra -m venv $Venv
        } else {
            & $py.Exe -m venv $Venv
        }
    }
}

$target = if ($Voice) { ".[voice]" } else { "." }
Step "Installing pinned dependencies ($target)"
if ($uv) {
    & $uv.Source pip install --quiet --python $VenvPython -e $target
} else {
    & $VenvPython -m pip install --quiet --disable-pip-version-check -e $target
}

$ver = & $VenvPython -m freefall.cli --version
if ($LASTEXITCODE -ne 0) { Fail "Installation verification failed." }
Write-Host "    Installed: $ver" -ForegroundColor Green

if ($Shortcut) {
    Step "Creating Desktop shortcut"
    $desktop = [Environment]::GetFolderPath("Desktop")
    $lnkPath = Join-Path $desktop "Voice-control-agent.lnk"
    $shell = New-Object -ComObject WScript.Shell
    $sc = $shell.CreateShortcut($lnkPath)
    $sc.TargetPath = if (Test-Path $VenvPythonW) { $VenvPythonW } else { $VenvPython }
    $sc.Arguments = "-m freefall.desktop"
    $sc.WorkingDirectory = $Root
    $ico = Join-Path $Root "src\freefall\agent.ico"
    if (Test-Path $ico) { $sc.IconLocation = $ico }
    $sc.Description = "Voice-control-agent Desktop"
    $sc.Save()
    Write-Host "    Shortcut saved to $lnkPath" -ForegroundColor Green
}

if ($Doctor) {
    Step "Running system diagnostics"
    & $VenvPython -m freefall.cli doctor
}

Step "Ready!"
Write-Host "    Desktop UI:  $VenvPythonW -m freefall.desktop"
Write-Host "    Doctor:      $VenvPython -m freefall.cli doctor"
Write-Host "    Safe demo:   $VenvPython -m freefall.cli run --provider fake:demo --text `"demo`""

if ($Launch) {
    Start-Process -FilePath (if (Test-Path $VenvPythonW) { $VenvPythonW } else { $VenvPython }) -ArgumentList "-m", "freefall.desktop" -WorkingDirectory $Root
}
