"""Mock payment provider.

A stand-in for a real card processor, with knobs for latency, failures and
timeouts. Charges are idempotent by `reference`: sending the same reference
twice returns the first outcome and never charges twice.

State is in memory, which is fine for a mock: restarting it forgets every
charge, exactly like losing a real provider's sandbox. Run one process only.

Run: uvicorn payment_mock.main:app --port 8001
"""

import asyncio
import os
import random
import uuid
from collections import Counter

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

app = FastAPI(title="SeatRush mock payment provider")


class Config(BaseModel):
    latency_ms: int = Field(default=50, ge=0)
    latency_jitter_ms: int = Field(default=20, ge=0)
    failure_rate: float = Field(default=0.0, ge=0, le=1)
    timeout_rate: float = Field(default=0.0, ge=0, le=1)
    # How long a "timed out" request hangs. Must exceed the client's timeout.
    hang_seconds: float = Field(default=10.0, ge=0)


config = Config(
    latency_ms=int(os.getenv("PAYMENT_LATENCY_MS", "50")),
    latency_jitter_ms=int(os.getenv("PAYMENT_LATENCY_JITTER_MS", "20")),
    failure_rate=float(os.getenv("PAYMENT_FAILURE_RATE", "0")),
    timeout_rate=float(os.getenv("PAYMENT_TIMEOUT_RATE", "0")),
    hang_seconds=float(os.getenv("PAYMENT_HANG_SECONDS", "10")),
)

charges: dict[str, dict] = {}


class ChargeIn(BaseModel):
    reference: str
    amount_cents: int = Field(gt=0)


@app.get("/healthz")
async def healthz() -> dict:
    return {"status": "ok"}


@app.get("/config")
async def get_config() -> Config:
    return config


@app.put("/config")
async def put_config(new: Config) -> Config:
    global config
    config = new
    return config


@app.post("/reset")
async def reset() -> dict:
    charges.clear()
    return {"status": "reset"}


@app.get("/stats")
async def stats() -> dict:
    """Charge counts by status: the provider's side of the ledger."""
    return dict(Counter(charge["status"] for charge in charges.values()))


@app.post("/charges")
async def create_charge(body: ChargeIn):
    existing = charges.get(body.reference)
    if existing is not None:
        if existing["status"] == "PENDING":
            return JSONResponse(existing, status_code=409)
        return JSONResponse(existing, status_code=402 if existing["status"] == "FAILED" else 200)

    # Record the charge before doing anything slow, so a status query made
    # after a client timeout sees PENDING instead of "never heard of it".
    record = charges[body.reference] = {
        "reference": body.reference,
        "amount_cents": body.amount_cents,
        "status": "PENDING",
        "provider_ref": None,
    }
    cfg = config
    await asyncio.sleep((cfg.latency_ms + random.uniform(0, cfg.latency_jitter_ms)) / 1000)

    roll = random.random()
    if roll < cfg.failure_rate:
        record["status"] = "FAILED"
        return JSONResponse(record, status_code=402)

    timed_out = roll < cfg.failure_rate + cfg.timeout_rate
    if timed_out and random.random() < 0.5:
        # Timeout flavour 1: the money never moved, and the caller is left hanging.
        record["status"] = "FAILED"
        await asyncio.sleep(cfg.hang_seconds)
        return JSONResponse(record, status_code=402)

    record["status"] = "SUCCEEDED"
    record["provider_ref"] = f"mock_{uuid.uuid4().hex[:16]}"
    if timed_out:
        # Timeout flavour 2, the dangerous one: the charge went through, but
        # the caller never hears about it.
        await asyncio.sleep(cfg.hang_seconds)
    return record


@app.get("/charges/{reference}")
async def get_charge(reference: str) -> dict:
    record = charges.get(reference)
    if record is None:
        raise HTTPException(status_code=404, detail="charge_not_found")
    return record


@app.post("/charges/{reference}/refund")
async def refund(reference: str) -> dict:
    record = charges.get(reference)
    if record is None:
        raise HTTPException(status_code=404, detail="charge_not_found")
    if record["status"] == "REFUNDED":
        return record  # refunds are idempotent too
    if record["status"] != "SUCCEEDED":
        raise HTTPException(status_code=409, detail=f"cannot_refund_{record['status'].lower()}")
    record["status"] = "REFUNDED"
    return record
