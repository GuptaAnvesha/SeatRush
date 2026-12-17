# Results

Every number in this file must come from a real run on this machine, with the command and date beside it. `tools\bench.ps1` prints both at the end of each run, and the figures are in the `results\*_stats.csv` file it names.

No benchmark has been run yet. The tables below are empty on purpose.

## Machine

| Item | Value |
|---|---|
| CPU | |
| RAM | |
| Docker Desktop resources | |
| OS | |

## V1 against V2 (Phase 1 and 2)

Scenario `race`, 1,000 users, 100 seats.

| Strategy | Oversold seats | Requests/s | p50 ms | p95 ms | p99 ms | Command | Date |
|---|---|---|---|---|---|---|---|
| naive (V1) | | | | | | | |
| pessimistic | | | | | | | |
| optimistic | | | | | | | |
| conditional | | | | | | | |

## Payments under failure (Phase 3)

Scenario `flaky_payments`: 20% failures, 5% timeouts.

| Strategy | I1 to I5 | Requests/s | p99 ms | Command | Date |
|---|---|---|---|---|---|
| | | | | | |

Scenario `retry_storm`: retried requests and duplicate charges.

| Strategy | Retried requests | Duplicate charges | Command | Date |
|---|---|---|---|---|
| | | | | |

## V3 against V2 (Phase 4)

| Strategy | Requests/s | p99 ms `/holds` | Command | Date |
|---|---|---|---|---|
| conditional (V2) | | | | |
| redis (V3) | | | | |

## Admission control (Phase 5)

| Users | DB connections in use (peak) | p99 ms | Bot requests throttled | Normal-user success rate | Command | Date |
|---|---|---|---|---|---|---|
| | | | | | | |

## Highest stable load

| Users | Seats | Strategy | Notes | Command | Date |
|---|---|---|---|---|---|
| | | | | | |
