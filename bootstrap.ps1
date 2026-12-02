param(
    [ValidateSet("chat", "phone")]
    [string]$Mode = "chat",
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$AppArgs
)

$ErrorActionPreference = "Stop"

function Get-PythonCandidates {
    $candidates = @()
    $launcher = Get-Command "py.exe" -CommandType Application -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($launcher) {
        $candidates += [pscustomobject]@{ Path = $launcher.Source; Prefix = @("-3") }
    }

    foreach ($name in @("python.exe", "python3.exe")) {
        $command = Get-Command $name -CommandType Application -ErrorAction SilentlyContinue |
            Select-Object -First 1
        if ($command) {
            $candidates += [pscustomobject]@{ Path = $command.Source; Prefix = @() }
        }
    }

    $roots = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Python"),
        $env:ProgramFiles
    ) | Where-Object { $_ -and (Test-Path $_) }
    foreach ($root in $roots) {
        Get-ChildItem -Path $root -Directory -Filter "Python3*" -ErrorAction SilentlyContinue |
            ForEach-Object {
                $executable = Join-Path $_.FullName "python.exe"
                if (Test-Path $executable) {
                    $candidates += [pscustomobject]@{ Path = $executable; Prefix = @() }
                }
            }
    }

    return $candidates
}

function Find-CompatiblePython {
    foreach ($candidate in Get-PythonCandidates) {
        $checkArgs = @($candidate.Prefix) + @(
            "-c",
            "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)"
        )
        $null = & $candidate.Path @checkArgs 2>$null
        if ($LASTEXITCODE -eq 0) {
            return $candidate
        }
    }
    return $null
}

function Show-PythonInstallHelp {
    Write-Host ""
    Write-Host "Python 3.11 or newer is required. Install it from https://www.python.org/downloads/windows/"
    Write-Host "Then run this launcher again."
}

$originalLocation = Get-Location
$python = Find-CompatiblePython
if (-not $python) {
    $winget = Get-Command "winget.exe" -CommandType Application -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if (-not $winget) {
        Write-Host "Python 3.11 or newer was not found, and winget is unavailable."
        Show-PythonInstallHelp
        exit 1
    }

    Write-Host "Installing Python 3.14 for this Windows user..."
    & $winget.Source install --id Python.Python.3.14 --exact --scope user `
        --accept-package-agreements --accept-source-agreements --silent
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Python installation failed."
        Show-PythonInstallHelp
        exit 1
    }

    $machinePath = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    $env:Path = @($machinePath, $userPath) -join ";"
    $python = Find-CompatiblePython
    if (-not $python) {
        Write-Host "Python was installed but could not be found in this session."
        Show-PythonInstallHelp
        exit 1
    }
}

$venvPath = Join-Path $PSScriptRoot ".venv"
$venvPython = Join-Path $venvPath "Scripts\python.exe"
if (Test-Path $venvPython) {
    $null = & $venvPython -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" 2>$null
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Updating the project's virtual environment to a supported Python version..."
        $venvArgs = @($python.Prefix) + @("-m", "venv", "--upgrade", $venvPath)
        & $python.Path @venvArgs
        if ($LASTEXITCODE -ne 0) {
            Write-Host "Could not update .venv. Repair or remove that virtual environment, then retry."
            exit 1
        }
    }
} else {
    Write-Host "Creating an isolated Python environment..."
    $venvArgs = @($python.Prefix) + @("-m", "venv", $venvPath)
    & $python.Path @venvArgs
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Could not create .venv."
        exit 1
    }
}

if (-not (Test-Path $venvPython)) {
    Write-Host "The virtual environment does not contain its Python executable."
    exit 1
}

$manifestHash = (Get-FileHash (Join-Path $PSScriptRoot "pyproject.toml") -Algorithm SHA256).Hash
$environmentVersion = (& $venvPython -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')").Trim()
if ($LASTEXITCODE -ne 0) {
    Write-Host "Could not run Python from .venv."
    exit 1
}
$dependencyMarker = Join-Path $venvPath "pcagent-dependencies.sha256"
$expectedMarker = "$manifestHash|$environmentVersion"
$needsInstall = -not (Test-Path $dependencyMarker)
if (-not $needsInstall) {
    $needsInstall = (Get-Content $dependencyMarker -Raw).Trim() -ne $expectedMarker
}

$moduleCheck = "import importlib.util,sys; names=('docx','openpyxl','pypdf','PIL','imageio_ffmpeg','edge_tts','numpy'); sys.exit(1 if any(importlib.util.find_spec(n) is None for n in names) else 0)"
$null = & $venvPython -c $moduleCheck 2>$null
if ($LASTEXITCODE -ne 0) {
    $needsInstall = $true
}
$null = & $venvPython -m pip check 2>$null
if ($LASTEXITCODE -ne 0) {
    $needsInstall = $true
}

if ($needsInstall) {
    Write-Host "Checking and installing PC Agent runtime packages..."
    Push-Location $PSScriptRoot
    try {
        & $venvPython -m pip install ".[all]"
        if ($LASTEXITCODE -ne 0) {
            Write-Host "Package installation failed. Check your internet connection and try again."
            exit 1
        }
        Set-Content -Path $dependencyMarker -Value $expectedMarker -NoNewline
    } finally {
        Pop-Location
    }
} else {
    Write-Host "Python and required packages are ready."
}

Set-Location $originalLocation
$launchArgs = @((Join-Path $PSScriptRoot "agent_chat.py"))
if ($Mode -eq "phone") {
    $launchArgs += "--lan"
}
if ($AppArgs) {
    $launchArgs += $AppArgs
}
& $venvPython @launchArgs
exit $LASTEXITCODE
