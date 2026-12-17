# Load tests

Locust runs on the host, not in a container.

```powershell
pip install -r requirements-loadtest.txt
.\tools\bench.ps1 -Strategy conditional -Scenario race -Users 1000 -Seats 100
```

`tools\bench.ps1` resets the data, seeds an event, runs one scenario from `locustfile.py` and then runs `tools/verify.py`.

| Scenario | What it does |
|---|---|
| `race` | Every user tries to hold and pay for any seat |
| `hot_seat` | Every user targets the same seat |
| `flaky_payments` | `race` with 20% payment failures and 5% timeouts |
| `retry_storm` | Users retry payment immediately with the same idempotency key |
| `bots` | A share of users hammer `/holds` and ignore `Retry-After` |

In the `bots` scenario bots are simulated with a fixed user id each, so the per-user bucket is what throttles them.
