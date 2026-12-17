<#
.SYNOPSIS
  One benchmark run: reset, seed, load test, verify.

.EXAMPLE
  .\tools\bench.ps1 -Strategy naive -Scenario race -Users 1000 -Seats 100
  .\tools\bench.ps1 -Strategy conditional -Scenario flaky_payments
  .\tools\bench.ps1 -Strategy redis -Scenario bots -Admission -Users 5000

.NOTES
  Locust runs on the host: pip install -r requirements-loadtest.txt
  Results (Locust CSV files) go to .\results\. Copy the numbers into
  RESULTS.md together with the command line and date this script prints.
#>
param(
    [ValidateSet("naive", "pessimistic", "optimistic", "conditional", "redis")]
    [string]$Strategy = "conditional",
    [ValidateSet("race", "hot_seat", "flaky_payments", "retry_storm", "bots")]
    [string]$Scenario = "race",
    [int]$Users = 1000,
    [int]$Seats = 100,
    [int]$SpawnRate = 200,
    [string]$RunTime = "60s",
    [switch]$Admission,
    [switch]$RateLimit,
    [string]$Only = "",
    [int]$SettleSeconds = 20
)

$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

function Invoke-Checked([scriptblock]$Command, [string]$What) {
    & $Command
    if ($LASTEXITCODE -ne 0) { throw "$What failed (exit code $LASTEXITCODE)" }
}

$env:BOOKING_STRATEGY = $Strategy
$env:ADMISSION_REQUIRED = if ($Admission) { "true" } else { "false" }
$env:RATE_LIMIT_ENABLED = if ($RateLimit -or $Scenario -eq "bots") { "true" } else { "false" }

Write-Host "==> starting stack (strategy=$Strategy)" -ForegroundColor Cyan
Invoke-Checked { docker compose up -d --wait } "docker compose up"

Write-Host "==> resetting data" -ForegroundColor Cyan
Invoke-Checked { docker compose run --rm -T api python -m tools.reset --strategy $Strategy } "reset"

$flaky = $Scenario -in @("flaky_payments", "retry_storm")
$paymentConfig = @{
    latency_ms        = 50
    latency_jitter_ms = 20
    failure_rate      = $(if ($flaky) { 0.20 } else { 0.0 })
    timeout_rate      = $(if ($flaky) { 0.05 } else { 0.0 })
    hang_seconds      = 10
} | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://localhost:8001/reset | Out-Null
Invoke-RestMethod -Method Put -Uri http://localhost:8001/config -ContentType "application/json" -Body $paymentConfig | Out-Null

Write-Host "==> seeding $Seats seats" -ForegroundColor Cyan
$seedOutput = docker compose run --rm -T api python -m tools.seed --seats $Seats
if ($LASTEXITCODE -ne 0) { throw "seed failed" }
$eventId = ($seedOutput | Select-Object -Last 1).Trim()

New-Item -ItemType Directory -Force results | Out-Null
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$prefix = "results/$Strategy-$Scenario-u$Users-s$Seats-$stamp"

$env:SCENARIO = $Scenario
$env:EVENT_ID = $eventId
$env:USE_QUEUE = if ($Admission) { "1" } else { "0" }

Write-Host "==> load test: $Scenario, $Users users, event $eventId" -ForegroundColor Cyan
# Locust exits non-zero when any request failed, which is expected under
# contention, so its exit code is not checked.
locust -f loadtest/locustfile.py --headless -u $Users -r $SpawnRate -t $RunTime `
    --host http://localhost:8000 --csv $prefix --only-summary

Write-Host "==> waiting $SettleSeconds s for in-flight payments to settle" -ForegroundColor Cyan
Start-Sleep -Seconds $SettleSeconds

if (-not $Only -and $Strategy -eq "naive") { $Only = "I1,I2" }
$verifyArgs = @("--payment-url", "http://payment:8001")
if ($Only) { $verifyArgs += @("--only", $Only) }

Write-Host "==> verify" -ForegroundColor Cyan
docker compose run --rm -T api python -m tools.verify @verifyArgs
$verifyExit = $LASTEXITCODE

Write-Host ""
Write-Host "date:    $(Get-Date -Format 'yyyy-MM-dd HH:mm')"
Write-Host "command: .\tools\bench.ps1 -Strategy $Strategy -Scenario $Scenario -Users $Users -Seats $Seats -SpawnRate $SpawnRate -RunTime $RunTime$(if ($Admission) {' -Admission'})$(if ($RateLimit) {' -RateLimit'})"
Write-Host "csv:     ${prefix}_stats.csv"
Write-Host "verify:  exit code $verifyExit"
exit $verifyExit
