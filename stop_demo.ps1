<#
.SYNOPSIS
    Stop the demonstration: both windows, and the servers inside them.

.DESCRIPTION
    Closes what start_demo.ps1 opened. It works two ways round, because
    either on its own can miss something: the windows it recorded when it
    started, with everything running inside them, and then whatever is still
    listening on the two ports.

    The port sweep only stops a process it recognises as one of these two
    servers, by name. Something else of yours listening on 3000 is reported
    and left alone.

    demo.db is left exactly as it is, so .\start_demo.ps1 without -Reset
    picks the same demonstration back up.

.EXAMPLE
    .\stop_demo.ps1
#>
[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"

$StateFile = Join-Path $env:TEMP "career-mentor-demo.json"
$Ports = @(8000, 3000)

# Process names a demonstration server runs as. A port held by anything else
# is somebody else's work and is not stopped.
$OwnNames = @("python", "pythonw", "node", "npm", "powershell", "pwsh", "cmd", "conhost")

$stopped = 0
$notes = @()

function Stop-ProcessTree {
    <#
        Stop one process and everything it started, children first.

        The windows are PowerShell hosts, and the server is a child of the
        host. Stopping the host alone on Windows can leave the child holding
        the port, which is the failure this walks around.
    #>
    param([int]$ProcessId)

    $count = 0
    $children = Get-CimInstance Win32_Process -Filter "ParentProcessId = $ProcessId" -ErrorAction SilentlyContinue
    foreach ($child in $children) {
        $count += Stop-ProcessTree -ProcessId ([int]$child.ProcessId)
    }
    $process = Get-Process -Id $ProcessId -ErrorAction SilentlyContinue
    if ($null -ne $process) {
        try {
            Stop-Process -Id $ProcessId -Force -ErrorAction Stop
            $count += 1
        }
        catch {
            $script:notes += "  could not stop process $ProcessId ($($process.ProcessName)): $($_.Exception.Message)"
        }
    }
    return $count
}

Write-Host ""
Write-Host "Stopping the demonstration." -ForegroundColor White

# ---------------------------------------------------------------------------
# What start_demo.ps1 recorded
# ---------------------------------------------------------------------------
if (Test-Path $StateFile) {
    $state = $null
    try {
        $state = Get-Content $StateFile -Raw | ConvertFrom-Json
    }
    catch {
        $notes += "  the record of the last start could not be read, so only the ports were checked."
    }
    if ($null -ne $state) {
        foreach ($name in @("api_window", "web_window")) {
            $windowId = [int]$state.$name
            if ($windowId -le 0) {
                continue
            }
            # Only if it is still a console host. Windows reuses process
            # ids, and a recorded id that now belongs to something else is
            # not something to stop on the strength of a stale file.
            $window = Get-Process -Id $windowId -ErrorAction SilentlyContinue
            if ($null -eq $window) {
                continue
            }
            if (@("powershell", "pwsh") -notcontains $window.ProcessName) {
                $notes += "  process $windowId is now $($window.ProcessName), not one of the demonstration windows. Left alone."
                continue
            }
            $stopped += Stop-ProcessTree -ProcessId $windowId
        }
    }
    Remove-Item $StateFile -Force -ErrorAction SilentlyContinue
}
else {
    $notes += "  no record of a start was found, so the two ports were checked instead."
}

# ---------------------------------------------------------------------------
# Whatever is still holding the ports
# ---------------------------------------------------------------------------
foreach ($port in $Ports) {
    $listeners = Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue
    foreach ($listener in $listeners) {
        $owner = Get-Process -Id $listener.OwningProcess -ErrorAction SilentlyContinue
        if ($null -eq $owner) {
            continue
        }
        if ($OwnNames -contains $owner.ProcessName) {
            $stopped += Stop-ProcessTree -ProcessId $owner.Id
        }
        else {
            $notes += "  port $port is held by $($owner.ProcessName) (process $($owner.Id)), which is not one of the demonstration servers. Left alone."
        }
    }
}

Start-Sleep -Milliseconds 500

Write-Host ""
if ($stopped -gt 0) {
    Write-Host "Stopped $stopped process(es)." -ForegroundColor Green
}
else {
    Write-Host "Nothing was running." -ForegroundColor Yellow
}

foreach ($note in $notes) {
    Write-Host $note -ForegroundColor Yellow
}

$busy = @()
foreach ($port in $Ports) {
    if ($null -ne (Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue)) {
        $busy += $port
    }
}
if ($busy.Count -gt 0) {
    Write-Host ""
    Write-Host "Still listening on: $($busy -join ', '). Close those windows by hand." -ForegroundColor Red
}
else {
    Write-Host "Ports 8000 and 3000 are free. demo.db is untouched." -ForegroundColor Green
}
Write-Host ""
