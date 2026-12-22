"""Order-status simulator.

Each order moves PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED on a clock derived
from its own prep time and ETA. One simulated minute lasts SIM_SECONDS_PER_MINUTE real seconds.
Status is computed from elapsed time (so it is correct even after a restart), persisted as
OrderEvent rows, and pushed to live subscribers (Server-Sent Events in the Genie app).
"""
from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import settings
from .db import Order, OrderEvent, SessionLocal, as_utc, utcnow

log = logging.getLogger("twiggy.simulator")

LIFECYCLE = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
TERMINAL = {"DELIVERED", "CANCELLED"}
CANCELLABLE = {"PLACED", "ACCEPTED", "PREPARING"}


def stage_offsets(o: Order) -> dict[str, float]:
    """Simulated minutes after placement at which each status begins."""
    prep = max(int(o.prep_minutes or 10), 3)
    eta = max(int(o.eta_minutes or prep + 10), prep + 2)
    return {"PLACED": 0.0, "ACCEPTED": 1.0, "PREPARING": 2.0, "OUT_FOR_DELIVERY": float(prep), "DELIVERED": float(eta)}


def elapsed_sim_minutes(o: Order) -> float:
    secs = (utcnow() - as_utc(o.placed_at)).total_seconds()
    return secs / max(settings.sim_seconds_per_minute, 0.001)


def computed_status(o: Order) -> str:
    if o.status == "CANCELLED":
        return "CANCELLED"
    m = elapsed_sim_minutes(o)
    status = "PLACED"
    for s, off in stage_offsets(o).items():
        if m >= off:
            status = s
    return status


def snapshot(o: Order) -> dict[str, Any]:
    if o.status in TERMINAL:
        remaining = 0
    else:
        remaining = max(0, round(stage_offsets(o)["DELIVERED"] - elapsed_sim_minutes(o)))
    return {"order_id": o.id, "status": o.status, "minutes_remaining": remaining}


def sync_order(db: Session, o: Order) -> bool:
    """Bring a stored order up to its computed status, writing one event per status passed."""
    if o.status in TERMINAL:
        return False
    target = computed_status(o)
    cur_i = LIFECYCLE.index(o.status) if o.status in LIFECYCLE else 0
    tgt_i = LIFECYCLE.index(target)
    if tgt_i <= cur_i:
        return False
    placed = as_utc(o.placed_at)
    offsets = stage_offsets(o)
    from datetime import timedelta

    for s in LIFECYCLE[cur_i + 1: tgt_i + 1]:
        at = placed + timedelta(seconds=offsets[s] * settings.sim_seconds_per_minute)
        db.add(OrderEvent(order_id=o.id, status=s, at=at))
    o.status = target
    db.flush()
    publish(o)
    return True


# ---------------------------------------------------------------------------------------------
# live updates
# ---------------------------------------------------------------------------------------------

_loop: asyncio.AbstractEventLoop | None = None
_subs: dict[int, set[asyncio.Queue]] = defaultdict(set)


def publish(o: Order) -> None:
    payload = {"type": "order_status", **snapshot(o)}
    loop = _loop
    if loop is None:
        return
    for q in list(_subs.get(o.user_id, ())):
        loop.call_soon_threadsafe(q.put_nowait, payload)


def subscribe(user_id: int) -> asyncio.Queue:
    q: asyncio.Queue = asyncio.Queue()
    _subs[user_id].add(q)
    return q


def unsubscribe(user_id: int, q: asyncio.Queue) -> None:
    _subs[user_id].discard(q)


def _tick_once() -> int:
    changed = 0
    with SessionLocal() as db:
        rows = db.scalars(select(Order).where(Order.status.not_in(list(TERMINAL)))).all()
        for o in rows:
            changed += int(sync_order(db, o))
        db.commit()
    return changed


async def run_ticker() -> None:
    global _loop
    _loop = asyncio.get_running_loop()
    while True:
        try:
            await asyncio.to_thread(_tick_once)
        except Exception:  # pragma: no cover - keep ticking
            log.exception("simulator tick failed")
        await asyncio.sleep(settings.sim_tick_seconds)


def bind_loop(loop: asyncio.AbstractEventLoop) -> None:
    global _loop
    _loop = loop
