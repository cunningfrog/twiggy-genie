from datetime import timedelta

import pytest

from app import commerce
from app.commerce import CommerceError
from app.db import Confirmation, utcnow
from app.geo import delivery_eta, haversine_km


def test_search_filters_and_eta(db, make_user):
    u = make_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    res = commerce.search_restaurants(db, u, max_price=300, min_spice=4, max_eta_minutes=30)
    assert res["count"] > 0
    for r in res["restaurants"]:
        assert r["city"] == "Bengaluru" and r["accepting_orders"]
        for d in r["matching_dishes"]:
            assert d["price"] <= 300 and d["spice_level"] >= 4 and d["eta_minutes"] <= 30
            assert d["veg_type"] == "veg" and "peanut" not in d["allergens"]


def test_eta_is_prep_plus_distance_travel(db, make_user):
    u = make_user(city="Bengaluru")
    menu = commerce.get_menu(db, u, "R001")
    r = menu["restaurant"]
    km = haversine_km(u.lat, u.lng, 13.04221, 77.61355)
    d0 = menu["dishes"][0]
    assert d0["eta_minutes"] == delivery_eta(d0["prep_minutes"], km)
    assert r["distance_km"] == pytest.approx(km, abs=0.01)


def test_cuisine_and_rating_filters(db, make_user):
    u = make_user(city="Delhi")
    res = commerce.search_restaurants(db, u, cuisine="Desserts", min_rating=4.0)
    assert all(r["cuisine"] == "Desserts" and r["rating"] >= 4.0 for r in res["restaurants"])


def test_closed_restaurant_excluded_and_cannot_take_orders(db, make_user):
    u = make_user(city="Bengaluru")
    ids = {r["id"] for r in commerce.search_restaurants(db, u, limit=25)["restaurants"]}
    assert "R013" not in ids  # closed in the dataset
    dish = commerce.get_menu(db, u, "R013")["dishes"][0]
    with pytest.raises(CommerceError) as e:
        commerce.add_to_cart(db, u, dish["id"])
    assert e.value.code == "RESTAURANT_CLOSED"


def test_allergen_and_diet_blocked_with_alternatives(db, make_user):
    u = make_user(diet="veg", allergens=[], city="Bengaluru")
    with pytest.raises(CommerceError) as e:
        commerce.add_to_cart(db, u, "D0002")  # Chettinad Chicken
    assert e.value.code == "DIET_CONFLICT"
    assert e.value.details["safe_alternatives"]
    u2 = make_user(diet="nonveg", allergens=["gluten"], city="Bengaluru")
    with pytest.raises(CommerceError) as e:
        commerce.add_to_cart(db, u2, "D0003")  # Rava Upma: gluten, tree_nut
    assert e.value.code == "ALLERGEN_CONFLICT"
    # A per-request allergen (stricter only) is enforced too.
    with pytest.raises(CommerceError):
        commerce.add_to_cart(db, u2, "D0003", avoid_allergens=["tree nut"])


def test_one_restaurant_per_cart(db, make_user):
    u = make_user(city="Bengaluru")
    commerce.add_to_cart(db, u, "D0001")
    other = next(d for d in commerce.get_menu(db, u, "R007")["dishes"] if d["safe_for_you"])
    with pytest.raises(CommerceError) as e:
        commerce.add_to_cart(db, u, other["id"])
    assert e.value.code == "CART_HAS_OTHER_RESTAURANT"
    res = commerce.add_to_cart(db, u, other["id"], replace_cart=True)
    assert [i["dish_id"] for i in res["cart"]["items"]] == [other["id"]]


def test_set_and_remove(db, make_user):
    u = make_user()
    commerce.add_to_cart(db, u, "D0001")
    assert commerce.add_to_cart(db, u, "D0001", quantity=3, mode="set")["cart"]["item_count"] == 3
    assert commerce.add_to_cart(db, u, "D0001", mode="remove")["cart"]["items"] == []


def test_confirmation_flow_rules(db, make_user):
    u = make_user()
    with pytest.raises(CommerceError) as e:
        commerce.place_order(db, u, "cnf_made_up")
    assert e.value.code == "INVALID_CONFIRMATION"
    commerce.add_to_cart(db, u, "D0001")
    p = commerce.preview_order(db, u)
    # another user cannot use it
    other = make_user()
    with pytest.raises(CommerceError) as e:
        commerce.place_order(db, other, p["confirmation_id"])
    assert e.value.code == "INVALID_CONFIRMATION"
    # cart change invalidates it
    commerce.add_to_cart(db, u, "D0001", quantity=2, mode="set")
    with pytest.raises(CommerceError) as e:
        commerce.place_order(db, u, p["confirmation_id"])
    assert e.value.code == "CART_CHANGED"
    # a newer preview replaces the older one
    p2 = commerce.preview_order(db, u)
    p3 = commerce.preview_order(db, u)
    with pytest.raises(CommerceError) as e:
        commerce.place_order(db, u, p2["confirmation_id"])
    assert e.value.code == "CONFIRMATION_EXPIRED"
    # expiry
    db.get(Confirmation, p3["confirmation_id"]).expires_at = utcnow() - timedelta(seconds=1)
    db.flush()
    with pytest.raises(CommerceError) as e:
        commerce.place_order(db, u, p3["confirmation_id"])
    assert e.value.code == "CONFIRMATION_EXPIRED"
    # valid -> placed once
    p4 = commerce.preview_order(db, u)
    res = commerce.place_order(db, u, p4["confirmation_id"])
    assert res["placed"] and res["order"]["status"] == "PLACED"
    assert commerce.view_cart(db, u)["items"] == []
    with pytest.raises(CommerceError) as e:
        commerce.place_order(db, u, p4["confirmation_id"])
    assert e.value.code == "CONFIRMATION_USED"


def test_high_value_needs_second_confirmation(db, make_user):
    u = make_user()
    commerce.add_to_cart(db, u, "D0001", quantity=7)  # 7 x 343 = 2401
    p = commerce.preview_order(db, u)
    assert p["high_value"] and p["requires_second_confirmation"]
    first = commerce.place_order(db, u, p["confirmation_id"])
    assert first["status"] == "NEEDS_HIGH_VALUE_CONFIRMATION" and not first["placed"]
    wrong = commerce.place_order(db, u, p["confirmation_id"], high_value_token="hv_wrong")
    assert not wrong["placed"]
    ok = commerce.place_order(db, u, p["confirmation_id"], high_value_token=first["high_value_token"])
    assert ok["placed"] and ok["order"]["total"] == 2401


def test_orders_are_private_and_cancellable(db, make_user):
    u, v = make_user(), make_user()
    commerce.add_to_cart(db, u, "D0001")
    order = commerce.place_order(db, u, commerce.preview_order(db, u)["confirmation_id"])["order"]
    with pytest.raises(CommerceError) as e:
        commerce.track_order(db, v, order["order_id"])
    assert e.value.code == "ORDER_NOT_FOUND"
    with pytest.raises(CommerceError):
        commerce.cancel_order(db, v, order["order_id"])
    assert commerce.cancel_order(db, u, order["order_id"])["status"] == "CANCELLED"
    with pytest.raises(CommerceError) as e:
        commerce.cancel_order(db, u, order["order_id"])
    assert e.value.code == "CANNOT_CANCEL"


def test_lifecycle_progresses(db, make_user, monkeypatch):
    from app import simulator
    from app.db import Order

    u = make_user()
    commerce.add_to_cart(db, u, "D0001")
    oid = commerce.place_order(db, u, commerce.preview_order(db, u)["confirmation_id"])["order"]["order_id"]
    o = db.get(Order, oid)
    o.placed_at = utcnow() - timedelta(hours=3)
    db.flush()
    t = commerce.track_order(db, u, oid)
    assert t["status"] == "DELIVERED"
    assert [e["status"] for e in t["timeline"]] == simulator.LIFECYCLE
    with pytest.raises(CommerceError):
        commerce.cancel_order(db, u, oid)
