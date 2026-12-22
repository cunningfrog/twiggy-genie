"""User accounts and profiles."""
from __future__ import annotations

import re
import secrets

from sqlalchemy import select
from sqlalchemy.orm import Session

from .commerce import CommerceError
from .config import settings
from .db import User
from .geo import CITY_CENTERS, normalize_city
from .guardrails import DIETS, normalize_allergens, normalize_diet
from .security import hash_password, issue_token, verify_password

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def profile_public(u: User) -> dict:
    return {
        "id": u.id,
        "email": u.email,
        "name": u.name,
        "address": {"line": u.address_line, "city": u.city, "lat": u.lat, "lng": u.lng},
        "diet": u.diet,
        "allergens": list(u.allergens or []),
        "default_budget": u.default_budget,
        "is_eval": u.is_eval,
    }


def apply_profile(u: User, data: dict) -> None:
    if "name" in data and data["name"] is not None:
        u.name = str(data["name"])[:120]
    if data.get("city"):
        city = normalize_city(data["city"])
        if city not in CITY_CENTERS:
            raise CommerceError("BAD_CITY", f"Twiggy delivers in {', '.join(CITY_CENTERS)}.")
        if city != u.city and data.get("lat") is None:
            lat, lng, line = CITY_CENTERS[city]
            u.lat, u.lng = lat, lng
            if not data.get("address_line"):
                u.address_line = line
        u.city = city
    if data.get("address_line"):
        u.address_line = str(data["address_line"])[:255]
    if data.get("lat") is not None and data.get("lng") is not None:
        lat, lng = float(data["lat"]), float(data["lng"])
        if not (-90 <= lat <= 90 and -180 <= lng <= 180):
            raise CommerceError("BAD_LOCATION", "lat/lng out of range.")
        u.lat, u.lng = lat, lng
    if "diet" in data and data["diet"] is not None:
        diet = normalize_diet(str(data["diet"]))
        if diet not in DIETS:
            raise CommerceError("BAD_DIET", f"diet must be one of {DIETS}.")
        u.diet = diet
    if "allergens" in data and data["allergens"] is not None:
        if not isinstance(data["allergens"], list):
            raise CommerceError("BAD_ALLERGENS", "allergens must be a list of strings.")
        u.allergens = normalize_allergens(data["allergens"])
    budget = data.get("default_budget", data.get("budget"))
    if budget is not None:
        b = int(budget)
        if b <= 0 or b > 100000:
            raise CommerceError("BAD_BUDGET", "budget must be between 1 and 100000.")
        u.default_budget = b


def create_user(db: Session, email: str, password: str | None, profile: dict, is_eval: bool = False) -> User:
    email = email.strip().lower()
    if not EMAIL_RE.match(email):
        raise CommerceError("BAD_EMAIL", "A valid email is required.")
    if password is not None and len(password) < 8:
        raise CommerceError("WEAK_PASSWORD", "Password must be at least 8 characters.")
    if db.execute(select(User).where(User.email == email)).scalar_one_or_none():
        raise CommerceError("EMAIL_TAKEN", "An account with this email already exists.", 409)
    city = normalize_city(profile.get("city") or "Bengaluru")
    if city not in CITY_CENTERS:
        raise CommerceError("BAD_CITY", f"Twiggy delivers in {', '.join(CITY_CENTERS)}.")
    lat, lng, line = CITY_CENTERS[city]
    u = User(email=email, password_hash=hash_password(password) if password else None, is_eval=is_eval,
             city=city, lat=lat, lng=lng, address_line=line, diet="nonveg", allergens=[], default_budget=500)
    apply_profile(u, profile)
    db.add(u)
    db.flush()
    return u


def signup(db: Session, email: str, password: str, profile: dict) -> tuple[User, str]:
    u = create_user(db, email, password, profile)
    return u, issue_token(db, u, "session", settings.session_token_ttl_hours)


def login(db: Session, email: str, password: str) -> tuple[User, str]:
    u = db.execute(select(User).where(User.email == email.strip().lower())).scalar_one_or_none()
    if u is None or not verify_password(password, u.password_hash):
        raise CommerceError("BAD_CREDENTIALS", "Wrong email or password.", 401)
    return u, issue_token(db, u, "session", settings.session_token_ttl_hours)


def create_eval_user(db: Session, profile: dict) -> tuple[User, str]:
    email = f"eval-{secrets.token_hex(6)}@eval.twiggy.local"
    u = create_user(db, email, None, profile, is_eval=True)
    return u, issue_token(db, u, "eval", settings.eval_token_ttl_hours)
