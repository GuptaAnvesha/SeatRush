"""Locust scenarios for SeatRush (PLAN.md section 9).

Normally started by tools\\bench.ps1. By hand (PowerShell):

    $env:SCENARIO = "race"; $env:EVENT_ID = "1"
    locust -f loadtest/locustfile.py --headless -u 1000 -r 200 -t 60s `
        --host http://localhost:8000

User count is Locust's -u. Seat count is set when the event is seeded.

Environment variables
    SCENARIO      race | hot_seat | flaky_payments | retry_storm | bots
    EVENT_ID      the event to buy from
    USE_QUEUE     "1" to go through the waiting room first
    BOT_SHARE     fraction of users that are bots (bots scenario), default 0.2
    MAX_ATTEMPTS  how many times a buyer tries to get a hold, default 3

Each simulated user gets its own X-Forwarded-For address so the per-IP rate
limit sees many clients instead of one laptop.
"""

import os
import random
import time
import uuid

from locust import HttpUser, between, constant, task
from locust.exception import StopUser

SCENARIO = os.getenv("SCENARIO", "race")
EVENT_ID = int(os.getenv("EVENT_ID", "1"))
USE_QUEUE = os.getenv("USE_QUEUE", "0") == "1"
BOT_SHARE = float(os.getenv("BOT_SHARE", "0.2"))
MAX_ATTEMPTS = int(os.getenv("MAX_ATTEMPTS", "3"))

_hot_seat: int | None = None


def _fake_ip() -> str:
    return f"10.{random.randint(0, 255)}.{random.randint(0, 255)}.{random.randint(1, 254)}"


def _retry_after(response, default: float = 1.0) -> float:
    try:
        return float(response.headers.get("Retry-After", default))
    except (TypeError, ValueError):
        return default


class Buyer(HttpUser):
    """A well-behaved customer: one purchase, honours Retry-After."""

    wait_time = between(0.05, 0.3)
    weight = max(1, round((1 - BOT_SHARE) * 100)) if SCENARIO == "bots" else 1

    def on_start(self) -> None:
        self.user_id = f"u-{uuid.uuid4().hex[:12]}"
        self.headers = {"X-User-Id": self.user_id, "X-Forwarded-For": _fake_ip()}
        self.attempts = 0
        if USE_QUEUE:
            self._wait_in_queue()

    def _wait_in_queue(self) -> None:
        self.client.post("/queue/join", json={"event_id": EVENT_ID}, headers=self.headers)
        while True:
            with self.client.get(
                "/queue/status",
                params={"event_id": EVENT_ID},
                headers=self.headers,
                catch_response=True,
            ) as response:
                if response.status_code == 200 and response.json().get("state") == "admitted":
                    self.headers["X-Admission-Token"] = response.json()["token"]
                    response.success()
                    return
                if response.status_code in (429, 503):
                    response.success()  # throttled while polling is expected
                    time.sleep(_retry_after(response))
                    continue
            time.sleep(1.0)

    def _target_seat(self) -> int | None:
        global _hot_seat
        if SCENARIO != "hot_seat":
            return None
        if _hot_seat is None:
            seats = self.client.get(
                f"/events/{EVENT_ID}/seats", headers=self.headers, name="/events/[id]/seats"
            ).json()
            _hot_seat = seats["available_seat_ids"][0]
        return _hot_seat

    def _hold(self) -> dict | None:
        body = {"event_id": EVENT_ID, "seat_id": self._target_seat()}
        with self.client.post(
            "/holds", json=body, headers=self.headers, catch_response=True
        ) as response:
            if response.status_code == 201:
                response.success()
                return response.json()
            if response.status_code == 409:
                response.success()  # losing the race is a correct outcome
                return None
            if response.status_code in (429, 503):
                response.failure(f"throttled {response.status_code}")
                time.sleep(_retry_after(response))
                return None
            response.failure(f"unexpected {response.status_code}")
            return None

    def _pay_once(self, hold_id: str, key: str):
        with self.client.post(
            f"/holds/{hold_id}/pay",
            headers={**self.headers, "Idempotency-Key": key},
            name="/holds/[id]/pay",
            catch_response=True,
        ) as response:
            if response.status_code == 200:
                response.success()
            elif response.status_code in (402, 409, 410):
                response.success()  # declined, lost the seat, or hold expired
            else:
                response.failure(f"pay {response.status_code}")
            return response

    def _pay(self, hold_id: str) -> None:
        key = str(uuid.uuid4())
        if SCENARIO == "retry_storm":
            # An impatient client: the same key, again and again, no waiting.
            for _ in range(5):
                if self._pay_once(hold_id, key).status_code == 200:
                    return
            return

        response = self._pay_once(hold_id, key)
        retries = 2 if SCENARIO == "flaky_payments" else 0
        while response.status_code in (402, 503) and retries > 0:
            retries -= 1
            if response.status_code == 503:
                time.sleep(_retry_after(response))
            # A declined card is retried as a NEW payment, so with a new key.
            response = self._pay_once(hold_id, str(uuid.uuid4()))

    @task
    def buy(self) -> None:
        self.attempts += 1
        hold = self._hold()
        if hold is not None:
            self._pay(hold["hold_id"])
            raise StopUser()
        if self.attempts >= MAX_ATTEMPTS:
            raise StopUser()


if SCENARIO == "bots":

    class Bot(HttpUser):
        """Hammers /holds as fast as it can, ignores Retry-After, never pays."""

        wait_time = constant(0)
        weight = max(1, round(BOT_SHARE * 100))

        def on_start(self) -> None:
            self.headers = {
                "X-User-Id": f"bot-{uuid.uuid4().hex[:12]}",
                "X-Forwarded-For": _fake_ip(),
            }

        @task
        def grab(self) -> None:
            with self.client.post(
                "/holds",
                json={"event_id": EVENT_ID},
                headers=self.headers,
                name="/holds [bot]",
                catch_response=True,
            ) as response:
                # Every outcome counts as "handled": the interesting number is
                # how many of these were answered with 429.
                response.success()
