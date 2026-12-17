<#
.SYNOPSIS
  Chaos scenarios: break something in the middle of a load test, then verify.

.EXAMPLE
  .\tools\chaos.ps1 -Scenario kill-api
  .\tools\chaos.ps1 -Scenario restart-redis -Strategy redis
  .\tools\chaos.ps1 -Scenario pause-postgres
  .\tools\chaos.ps1 -Scenario payment-down
  .\tools\chaos.ps1 -Scenario all

.NOTES
  Each scenario starts tools\bench.ps1 in a second PowerShell process, waits
  until the load test is under way, injects the fault, and lets bench.ps1
  finish. bench.ps1 ends by running tools/verify.py, and its exit code is the
  verdict. Write what you observe into docs\chaos.md.
#>
param(
    [Parameter(Mandatory)]
    [ValidateSet("kill-api", "restart-redis", "pause-postgres", "payment-down", "all")]
    [string]$Scenario,
    [ValidateSet("pessimistic", "optimistic", "conditional", "redis")]
    [string]$Strategy = "redis",
    [int]$Users = 1000,
    [int]$Seats = 100,
    [string]$RunTime = "90s",
    # Seconds to wait after launching bench.ps1 before injecting the fault.
    # Must cover stack start, reset and seed, so the fault lands mid-test.
    [int]$FaultAfter = 45
)

$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

function Invoke-Fault([string]$Name) {
    switch ($Name) {
        "kill-api" {
            $container = docker compose ps -q api | Select-Object -First 1
            Write-Host "!! killing API container $container" -ForegroundColor Red
            docker kill $container | Out-Null
            Start-Sleep -Seconds 10
            Write-Host "!! bringing the API replica back" -ForegroundColor Yellow
            docker compose up -d | Out-Null
        }
        "restart-redis" {
            # The container has no persistence, so this also wipes Redis.
            Write-Host "!! restarting Redis" -ForegroundColor Red
            docker compose restart redis | Out-Null
        }
        "pause-postgres" {
            Write-Host "!! pausing Postgres for 10 s" -ForegroundColor Red
            docker compose pause postgres | Out-Null
            Start-Sleep -Seconds 10
            docker compose unpause postgres | Out-Null
            Write-Host "!! Postgres resumed" -ForegroundColor Yellow
        }
        "payment-down" {
            Write-Host "!! stopping the payment service for 30 s" -ForegroundColor Red
            docker compose stop payment | Out-Null
            Start-Sleep -Seconds 30
            docker compose start payment | Out-Null
            Write-Host "!! payment service back" -ForegroundColor Yellow
        }
    }
}

function Invoke-Scenario([string]$Name) {
    Write-Host ""
    Write-Host "===== chaos: $Name (strategy=$Strategy) =====" -ForegroundColor Magenta

    # payment-down wipes the mock's memory, so flaky payments would add noise.
    $loadScenario = if ($Name -eq "payment-down") { "race" } else { "flaky_payments" }
    $benchArgs = @(
        "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "tools\bench.ps1",
        "-Strategy", $Strategy, "-Scenario", $loadScenario,
        "-Users", $Users, "-Seats", $Seats, "-RunTime", $RunTime, "-SettleSeconds", 40
    )
    $bench = Start-Process powershell -ArgumentList $benchArgs -NoNewWindow -PassThru

    Start-Sleep -Seconds $FaultAfter
    if ($bench.HasExited) { throw "bench.ps1 ended before the fault was injected" }
    Invoke-Fault $Name

    $bench.WaitForExit()
    $verdict = if ($bench.ExitCode -eq 0) { "PASS" } else { "FAIL" }
    $colour = if ($bench.ExitCode -eq 0) { "Green" } else { "Red" }
    Write-Host "===== ${Name}: verify $verdict (exit code $($bench.ExitCode)) =====" -ForegroundColor $colour
    return $bench.ExitCode
}

$names = if ($Scenario -eq "all") {
    @("kill-api", "restart-redis", "pause-postgres", "payment-down")
} else {
    @($Scenario)
}

$failures = 0
foreach ($name in $names) {
    if ((Invoke-Scenario $name) -ne 0) { $failures++ }
}
exit $failures
