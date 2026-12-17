# Two-minute demo

All commands are PowerShell, run from the repo root. Start the stack with Grafana first and open http://localhost:3000 (dashboard "SeatRush").

```powershell
docker compose --profile obs up -d --build --wait
```

**0:00 The problem.** "100 seats, 1,000 buyers arriving at once. The system must never sell a seat twice and never charge someone without giving them a seat."

**0:15 V1 oversells.**

```powershell
.\tools\bench.ps1 -Strategy naive -RunTime 20s
```

Point at the `FAIL I1` line and the oversold-seat count. "Read, check, write. Two requests both read AVAILABLE."

**0:45 V2 is correct.**

```powershell
.\tools\bench.ps1 -Strategy conditional -RunTime 20s
```

Point at `all checked invariants hold`. "One UPDATE with the check in its WHERE clause. The database decides the winner." Show the p99 panel.

**1:10 V3 is correct and fast.**

```powershell
.\tools\bench.ps1 -Strategy redis -RunTime 20s
```

"Losers are turned away by an atomic Lua script in Redis and never reach Postgres." Compare the p99 panel with the previous run.

**1:35 It survives failure.**

```powershell
.\tools\chaos.ps1 -Scenario restart-redis -RunTime 40s -FaultAfter 30
```

"Redis just lost everything mid-sale. The worker rebuilt it from Postgres, and the invariant checker still passes."

**1:55 Close.** Show the results table in `RESULTS.md`.

Replace the quoted claims with your measured numbers once `RESULTS.md` is filled in.
