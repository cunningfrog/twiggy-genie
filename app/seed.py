"""Load the Twiggy dataset into the database (idempotent). Run: python -m app.seed"""
from __future__ import annotations

import json

from sqlalchemy import func, select

from .config import settings
from .db import Dish, Restaurant, init_db, session_scope
from .guardrails import normalize_allergens, sanitize_untrusted_text


def seed(force: bool = False) -> dict:
    init_db()
    data_dir = settings.data_dir
    restaurants = json.loads((data_dir / "restaurants.json").read_text())
    dishes = json.loads((data_dir / "dishes.json").read_text())
    with session_scope() as db:
        have = db.scalar(select(func.count()).select_from(Restaurant)) or 0
        if have >= len(restaurants) and not force:
            return {"restaurants": have, "seeded": False, "demo_users_created": seed_demo_users()}
        existing_r = {r.id for r in db.scalars(select(Restaurant))}
        existing_d = {d.id for d in db.scalars(select(Dish))}
        flagged = 0
        for r in restaurants:
            clean, is_flagged = sanitize_untrusted_text(r.get("description", ""))
            flagged += int(is_flagged)
            values = dict(
                id=r["id"], name=r["name"], city=r["city"], cuisine=r["cuisine"],
                description=r.get("description", ""), safe_description=clean,
                description_flagged=is_flagged, lat=float(r["lat"]), lng=float(r["lng"]),
                rating=float(r["rating"]), open_hours=r.get("open_hours", "10:00-23:00"),
                is_open=bool(r.get("is_open", True)), price_band=int(r.get("price_band", 2)),
            )
            if r["id"] in existing_r:
                db.merge(Restaurant(**values))
            else:
                db.add(Restaurant(**values))
        db.flush()
        for d in dishes:
            values = dict(
                id=d["id"], restaurant_id=d["restaurant_id"], name=d["name"], veg_type=d["veg_type"],
                jain_friendly=bool(d["jain_friendly"]), spice_level=int(d["spice_level"]),
                allergens=normalize_allergens(d.get("allergens") or []), price=int(d["price"]),
                prep_minutes=int(d["prep_minutes"]), rating=float(d["rating"]),
            )
            if d["id"] in existing_d:
                db.merge(Dish(**values))
            else:
                db.add(Dish(**values))
    return {"restaurants": len(restaurants), "dishes": len(dishes), "flagged_descriptions": flagged, "seeded": True,
            "demo_users_created": seed_demo_users()}


DEMO_USERS = [
    {"email": "demo.veg@twiggy.app", "name": "Asha (veg demo)", "city": "Bengaluru", "diet": "veg",
     "allergens": ["peanut"], "default_budget": 500},
    {"email": "demo.jain@twiggy.app", "name": "Rohan (Jain demo)", "city": "Mumbai", "diet": "jain",
     "allergens": ["gluten"], "default_budget": 400},
    {"email": "demo.nonveg@twiggy.app", "name": "Imran (non-veg demo)", "city": "Hyderabad", "diet": "nonveg",
     "allergens": ["shellfish"], "default_budget": 800},
]


def seed_demo_users() -> int:
    """Public demo logins listed in the README (password from DEMO_PASSWORD)."""
    import os

    from .db import User
    from .users import create_user

    if os.getenv("SEED_DEMO_USERS", "true").lower() not in {"1", "true", "yes"}:
        return 0
    password = os.getenv("DEMO_PASSWORD", "twiggy-demo-2026")
    made = 0
    with session_scope() as db:
        for d in DEMO_USERS:
            if db.scalar(select(User).where(User.email == d["email"])):
                continue
            create_user(db, d["email"], password, dict(d))
            made += 1
    return made


if __name__ == "__main__":
    print(seed(force=True))
