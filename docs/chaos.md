# Chaos test log

No scenario has been run yet. Fill in one section per run of `tools\chaos.ps1`. Record what you saw, not what you expected.

For each scenario note the command, the date, the `verify.py` result, what clients saw during the fault (status codes, how long), and how long recovery took.

## Kill one API container

- Command: `.\tools\chaos.ps1 -Scenario kill-api`
- Date:
- verify.py:
- What happened:
- How it recovered:

## Restart Redis

- Command: `.\tools\chaos.ps1 -Scenario restart-redis -Strategy redis`
- Date:
- verify.py:
- What happened:
- How it recovered:

## Pause Postgres for 10 seconds

- Command: `.\tools\chaos.ps1 -Scenario pause-postgres`
- Date:
- verify.py:
- What happened:
- How it recovered:

## Payment service down for 30 seconds

- Command: `.\tools\chaos.ps1 -Scenario payment-down`
- Date:
- verify.py:
- What happened:
- How it recovered:
