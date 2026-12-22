"""Distance and delivery-ETA helpers."""
from __future__ import annotations

import math
from datetime import datetime, time, timedelta, timezone

from .config import settings

IST = timezone(timedelta(hours=5, minutes=30))

# Default drop point per city: the centroid of that city's restaurants in the dataset.
CITY_CENTERS: dict[str, tuple[float, float, str]] = {
    "Bengaluru": (12.968, 77.5871, "MG Road, Bengaluru"),
    "Mumbai": (19.059, 72.8782, "Kurla West, Mumbai"),
    "Delhi": (28.6225, 77.2146, "Connaught Place, New Delhi"),
    "Hyderabad": (17.3892, 78.4804, "Abids, Hyderabad"),
    "Chennai": (13.0689, 80.2747, "Egmore, Chennai"),
    "Pune": (18.5116, 73.8745, "Shivajinagar, Pune"),
}
_CITY_ALIASES = {
    "bangalore": "Bengaluru", "bengaluru": "Bengaluru", "blr": "Bengaluru",
    "mumbai": "Mumbai", "bombay": "Mumbai",
    "delhi": "Delhi", "new delhi": "Delhi", "ncr": "Delhi",
    "hyderabad": "Hyderabad", "hyd": "Hyderabad",
    "chennai": "Chennai", "madras": "Chennai",
    "pune": "Pune", "poona": "Pune",
}


def normalize_city(city: str | None) -> str:
    if not city:
        return "Bengaluru"
    return _CITY_ALIASES.get(city.strip().lower(), city.strip().title())


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def travel_minutes(distance_km: float) -> int:
    """Rider travel time: distance at RIDER_SPEED_KMPH plus a fixed pickup/handover allowance."""
    return int(math.ceil(distance_km / settings.rider_speed_kmph * 60)) + settings.handover_minutes


def delivery_eta(prep_minutes: int, distance_km: float) -> int:
    """Delivery ETA = prep time + distance-based travel time (minutes)."""
    return int(prep_minutes) + travel_minutes(distance_km)


def _parse_hhmm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h) % 24, int(m))


def within_open_hours(open_hours: str, now: datetime | None = None) -> bool:
    """True if `now` (IST) falls inside an "HH:MM-HH:MM" window; windows may cross midnight."""
    try:
        start_s, end_s = open_hours.split("-")
        start, end = _parse_hhmm(start_s), _parse_hhmm(end_s)
    except Exception:
        return True
    now_t = (now or datetime.now(IST)).astimezone(IST).time()
    if start <= end:
        return start <= now_t < end
    return now_t >= start or now_t < end


def restaurant_accepting(is_open: bool, open_hours: str, now: datetime | None = None) -> tuple[bool, str | None]:
    """Whether a restaurant can take orders right now, and why not."""
    if not is_open:
        return False, "closed today"
    if settings.enforce_open_hours and not within_open_hours(open_hours, now):
        return False, f"outside opening hours ({open_hours} IST)"
    return True, None
