<#
.SYNOPSIS
    Start the defence demonstration: the API and the dashboard, on demo.db.

.DESCRIPTION
    One command to put the whole system in front of somebody. It starts the
    pricing API and the dashboard in windows of their own, waits until each
    one is actually answering, and prints where to go and who to sign in as.

    Everything runs against demo.db. The database is named here rather than
    taken from whatever the terminal happens to have set, because the working
    database, app.db, holds real work and nothing in a demonstration should be
    one stale environment variable away from it. A DATABASE_URL already set in
    this terminal is ignored, and a run that would end up on app.db stops.

    With -Reset the database is rebuilt from empty by scripts/prepare_demo.py:
    the schema, thirty mentors, one of them with a record of price reviews, an
    administrator, and a few minutes of real traffic for the operations
    dashboard. Without it, the existing demo.db is kept as it is, and only
    built if it is missing.

    The dashboard is served as a production build, not the development server:
    it is what the defence will be looked at on, and it starts in a second
    rather than compiling each page on first visit. It is rebuilt when there
    is no build or when the web sources have changed since the last one.

.PARAMETER Reset
    Rebuild demo.db from empty before starting. Takes about five minutes,
    most of it the replayed traffic.

.PARAMETER Calls
    How many calls to replay into the operations dashboard when rebuilding.

.EXAMPLE
    .\start_demo.ps1 -Reset
    First run of the day, or whenever the demonstration should go back to
    exactly what the README describes.

.EXAMPLE
    .\start_demo.ps1
    Start again on the database that is already there.
#>
[CmdletBinding()]
param(
    [switch]$Reset,
    [int]$Calls = 150
)

$ErrorActionPreference = "Stop"

$Root = $PSScriptRoot
$WebDir = Join-Path $Root "web"
$VenvDir = Join-Path $Root ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$DatabaseFile = Join-Path $Root "demo.db"
$DatabaseUrl = "sqlite:///./demo.db"
$ApiUrl = "http://127.0.0.1:8000"
$WebUrl = "http://localhost:3000"
$StateFile = Join-Path $env:TEMP "career-mentor-demo.json"

$AdminEmail = "admin@example.com"
$DemoMentorEmail = "nyanchama.b@example.com"

# How long each half is given to come up. The API loads two models and the
# comparables table; the dashboard is a production build and should be quick.
$ApiTimeoutSeconds = 150
$WebTimeoutSeconds = 120

# What is read to decide whether the last build is still current. Everything
# that changes what Next.js would produce, and nothing that does not.
$BuildInputs = @(
    "src",
    "package.json",
    "package-lock.json",
    "next.config.mjs",
    "tailwind.config.ts",
    "postcss.config.mjs",
    "tsconfig.json"
)

function Write-Step {
    param([string]$Message)
    Write-Host ""
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Write-Problem {
    param([string]$Message)
    Write-Host ""
    Write-Host "FAILED: $Message" -ForegroundColor Red
}

# ---------------------------------------------------------------------------
# Guards
# ---------------------------------------------------------------------------
function Assert-DemoTarget {
    <#
        Refuse anything but demo.db.

        The check is on the value this script is about to hand its children,
        so it is the value that will actually be used rather than a reading of
        the current terminal. A demonstration that wrote into app.db would be
        found out long after the damage.
    #>
    if ($DatabaseUrl -notlike "*demo.db*") {
        Write-Problem "this script would run against '$DatabaseUrl', which is not demo.db."
        return $false
    }
    if ($DatabaseUrl -like "*app.db*") {
        Write-Problem "this script would run against app.db, which holds real work."
        return $false
    }
    if ($env:DATABASE_URL -and $env:DATABASE_URL -ne $DatabaseUrl) {
        Write-Host "  DATABASE_URL is set in this terminal to '$env:DATABASE_URL'." -ForegroundColor Yellow
        Write-Host "  Ignoring it: the demonstration always runs on demo.db." -ForegroundColor Yellow
    }
    return $true
}

function Assert-Prerequisites {
    if (-not (Test-Path $VenvPython)) {
        Write-Problem "no virtual environment at .venv. Create it and install requirements.txt."
        return $false
    }
    if (-not (Test-Path (Join-Path $Root "app_assets\model_info.json"))) {
        Write-Problem "app_assets is missing, so the API has no models to serve. Run: python scripts\prepare_app_assets.py"
        return $false
    }
    if (-not (Test-Path (Join-Path $WebDir "node_modules"))) {
        Write-Problem "web\node_modules is missing. Run: npm install --prefix web"
        return $false
    }
    return $true
}

function Test-PortIsBusy {
    param([int]$Port)
    $found = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue
    return $null -ne $found
}

# ---------------------------------------------------------------------------
# The database
# ---------------------------------------------------------------------------
function Build-DemoDatabase {
    <#
        Rebuild demo.db through scripts/prepare_demo.py.

        Run in this window rather than its own, so its summary is on the
        screen the operator is already reading and a failure stops the start
        instead of flashing past in a window that then closes.
    #>
    Write-Step "Rebuilding demo.db. This takes a few minutes: most of it is real traffic through the API."
    $was = $env:DATABASE_URL
    try {
        $env:DATABASE_URL = $DatabaseUrl
        # Out-Host, not the pipeline: this function returns whether the build
        # worked, and anything the script printed would otherwise be returned
        # along with it and tested as part of the answer. -u so the steps
        # appear as they happen rather than in one block at the end, which is
        # what Python does when its output is not going straight to a console.
        & $VenvPython -u (Join-Path $Root "scripts\prepare_demo.py") --count $Calls | Out-Host
    }
    finally {
        # Put the terminal back as it was. This script names the database for
        # the processes it starts and has no business changing the session.
        $env:DATABASE_URL = $was
    }
    if ($LASTEXITCODE -ne 0) {
        Write-Problem "scripts\prepare_demo.py failed. Nothing has been started."
        return $false
    }
    return $true
}

# ---------------------------------------------------------------------------
# The API
# ---------------------------------------------------------------------------
function Start-ApiWindow {
    <#
        The API in a window of its own, on demo.db.

        The virtual environment is activated by setting the two variables
        Activate.ps1 sets, rather than by calling it: a new window inherits
        the machine's execution policy, and a demonstration should not fall
        over because a script could not be run in it.
    #>
    $steps = @(
        "`$host.UI.RawUI.WindowTitle = 'Demo API - pricing service on demo.db'",
        "Set-Location '$Root'",
        "`$env:VIRTUAL_ENV = '$VenvDir'",
        "`$env:PATH = '$VenvDir\Scripts;' + `$env:PATH",
        "`$env:DATABASE_URL = '$DatabaseUrl'",
        "Write-Host 'Pricing API on $ApiUrl, reading demo.db. Close this window to stop it.' -ForegroundColor Cyan",
        "python -m uvicorn src.mentor.app:app --host 127.0.0.1 --port 8000"
    )
    $process = Start-Process -FilePath "powershell.exe" `
        -ArgumentList "-NoExit", "-ExecutionPolicy", "Bypass", "-Command", ($steps -join "; ") `
        -WorkingDirectory $Root -PassThru
    return $process
}

function Wait-ForApi {
    <#
        Wait until the API is serving both models and the comparables table.

        A 200 from /health is not enough: the server answers it while its
        models are missing, and a demonstration that got that far would fail
        on the first price instead of here, with an explanation.
    #>
    $deadline = (Get-Date).AddSeconds($ApiTimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $health = Invoke-RestMethod -Uri "$ApiUrl/health" -TimeoutSec 5
            if ($health.models_loaded -and $health.comparables_loaded) {
                return $true
            }
        }
        catch {
            # Not up yet. The loop is the wait.
        }
        Start-Sleep -Seconds 2
    }
    return $false
}

# ---------------------------------------------------------------------------
# The dashboard
# ---------------------------------------------------------------------------
function Test-BuildIsCurrent {
    <#
        Whether the existing production build can be used as it is.

        Two questions: is there a build at all, and is anything it was made
        from newer than it. BUILD_ID is written last, so its timestamp is when
        the build finished.
    #>
    $buildId = Join-Path $WebDir ".next\BUILD_ID"
    if (-not (Test-Path $buildId)) {
        return $false
    }
    $builtAt = (Get-Item $buildId).LastWriteTime
    foreach ($name in $BuildInputs) {
        $path = Join-Path $WebDir $name
        if (-not (Test-Path $path)) {
            continue
        }
        $newest = Get-ChildItem -Path $path -Recurse -File -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTime -Descending |
            Select-Object -First 1
        if ($null -eq $newest) {
            $newest = Get-Item $path
        }
        if ($newest.LastWriteTime -gt $builtAt) {
            Write-Host "  $name changed since the last build." -ForegroundColor Yellow
            return $false
        }
    }
    return $true
}

function Remove-NextBuild {
    $next = Join-Path $WebDir ".next"
    if (Test-Path $next) {
        Remove-Item -Recurse -Force $next -ErrorAction SilentlyContinue
    }
}

function Build-Dashboard {
    <#
        Build the dashboard, and once more without .next if that failed.

        The project lives in a OneDrive folder, where a half-synced .next
        makes the build stop on EINVAL from readlink. Deleting it and
        building again is the fix, and it is worth doing automatically the
        night before a defence.
    #>
    Write-Step "Building the dashboard. The first build takes a minute or two."
    Push-Location $WebDir
    try {
        # Out-Host for the same reason as in Build-DemoDatabase: what npm
        # prints belongs on the screen, not in this function's answer.
        npm run build | Out-Host
        if ($LASTEXITCODE -eq 0) {
            return $true
        }
        Write-Host ""
        Write-Host "  The build failed. Deleting .next and trying once more." -ForegroundColor Yellow
        Write-Host "  If this is the OneDrive readlink error, pause OneDrive syncing first." -ForegroundColor Yellow
        Remove-NextBuild
        npm run build | Out-Host
        return ($LASTEXITCODE -eq 0)
    }
    finally {
        Pop-Location
    }
}

function Start-WebWindow {
    $steps = @(
        "`$host.UI.RawUI.WindowTitle = 'Demo dashboard - Next.js on port 3000'",
        "Set-Location '$WebDir'",
        "Write-Host 'Dashboard on $WebUrl. Close this window to stop it.' -ForegroundColor Cyan",
        "npm run start"
    )
    $process = Start-Process -FilePath "powershell.exe" `
        -ArgumentList "-NoExit", "-ExecutionPolicy", "Bypass", "-Command", ($steps -join "; ") `
        -WorkingDirectory $WebDir -PassThru
    return $process
}

function Wait-ForDashboard {
    $deadline = (Get-Date).AddSeconds($WebTimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $answer = Invoke-WebRequest -Uri $WebUrl -TimeoutSec 5 -UseBasicParsing
            if ($answer.StatusCode -eq 200) {
                return $true
            }
        }
        catch {
            # Not up yet.
        }
        Start-Sleep -Seconds 2
    }
    return $false
}

# ---------------------------------------------------------------------------
# What was started, so stop_demo.ps1 can stop it
# ---------------------------------------------------------------------------
function Save-DemoState {
    <#
        Record the two windows, so stop_demo.ps1 has something to stop.

        Written as soon as each window exists rather than once both are
        answering: a dashboard that failed to start still left a window open,
        and the stop script is how it gets closed.
    #>
    param([int]$ApiWindowId, [int]$WebWindowId = 0)
    $state = [ordered]@{
        started_at = (Get-Date).ToString("s")
        root       = $Root
        api_window = $ApiWindowId
        web_window = $WebWindowId
        api_port   = 8000
        web_port   = 3000
    }
    $state | ConvertTo-Json | Out-File -FilePath $StateFile -Encoding utf8
}

# ---------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------
Write-Host ""
Write-Host "Career Mentor: session pricing demonstration" -ForegroundColor White
Write-Host "Database: demo.db. app.db and e2e.db are not touched."

if (-not (Assert-DemoTarget)) { exit 1 }
if (-not (Assert-Prerequisites)) { exit 1 }

if (Test-PortIsBusy -Port 8000) {
    Write-Problem "something is already listening on port 8000. Run .\stop_demo.ps1 first."
    exit 1
}
if (Test-PortIsBusy -Port 3000) {
    Write-Problem "something is already listening on port 3000. Run .\stop_demo.ps1 first."
    exit 1
}

if ($Reset) {
    if (-not (Build-DemoDatabase)) { exit 1 }
}
elseif (-not (Test-Path $DatabaseFile)) {
    Write-Host ""
    Write-Host "  demo.db does not exist yet, so it is being built." -ForegroundColor Yellow
    if (-not (Build-DemoDatabase)) { exit 1 }
}
else {
    Write-Step "Keeping the demo.db that is already here. Use -Reset to rebuild it."
}

Write-Step "Starting the pricing API"
$api = Start-ApiWindow
Save-DemoState -ApiWindowId $api.Id
if (-not (Wait-ForApi)) {
    Write-Problem "the API did not report its models ready within $ApiTimeoutSeconds seconds. Read the API window: it has the reason."
    exit 1
}
Write-Host "  API answering on $ApiUrl, with both models and the comparables table loaded." -ForegroundColor Green

if (Test-BuildIsCurrent) {
    Write-Step "The dashboard build is current, so it is not being rebuilt."
}
else {
    if (-not (Build-Dashboard)) {
        Write-Problem "the dashboard could not be built. The API is still running in its window."
        exit 1
    }
}

Write-Step "Starting the dashboard"
$web = Start-WebWindow
Save-DemoState -ApiWindowId $api.Id -WebWindowId $web.Id
if (-not (Wait-ForDashboard)) {
    Write-Problem "the dashboard did not answer on $WebUrl within $WebTimeoutSeconds seconds. Read the dashboard window: it has the reason."
    exit 1
}
Write-Host "  Dashboard answering on $WebUrl." -ForegroundColor Green

Write-Host ""
Write-Host "Ready." -ForegroundColor Green
Write-Host ""
Write-Host "  Dashboard      $WebUrl"
Write-Host "  API docs       $ApiUrl/docs"
Write-Host ""
Write-Host "  Administrator  $AdminEmail        (sign in, then open $WebUrl/admin)"
Write-Host "  Demo mentor    $DemoMentorEmail"
Write-Host ""
Write-Host "  Both passwords are in the README, under 'Run the defence demo'."
Write-Host ""
Write-Host "  Stop everything with: .\stop_demo.ps1"
Write-Host ""
