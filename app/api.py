"""Twiggy Commerce REST API (auth, profile, restaurants, cart, orders, eval token, live events)."""
from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

import anyio
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from . import commerce, simulator, users
from .commerce import CommerceError
from .config import settings
from .db import User, session_scope
from .security import bearer_from_header, revoke_token, user_for_token

router = APIRouter(prefix="/api")


def error_response(e: CommerceError) -> JSONResponse:
    return JSONResponse(e.to_dict(), status_code=e.status)


class AuthedUser:
    def __init__(self, user_id: int, token: str):
        self.id = user_id
        self.token = token


def require_user(authorization: str | None = Header(default=None)) -> AuthedUser:
    token = bearer_from_header(authorization)
    with session_scope() as db:
        u = user_for_token(db, token)
        if u is None:
            raise HTTPException(401, detail={"error_code": "UNAUTHORIZED", "message": "Missing or invalid bearer token."},
                                headers={"WWW-Authenticate": "Bearer"})
        return AuthedUser(u.id, token)


def run_for(user: AuthedUser, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Run a service call for the authenticated user in one transaction."""
    with session_scope() as db:
        u = db.get(User, user.id)
        return fn(db, u, *args, **kwargs)


# ---------------------------------------------------------------------------------------------
# auth and profile
# ---------------------------------------------------------------------------------------------


class ProfileIn(BaseModel):
    name: str | None = None
    city: str | None = None
    address_line: str | None = None
    lat: float | None = None
    lng: float | None = None
    diet: str | None = Field(default=None, description="veg | jain | eggetarian | nonveg")
    allergens: list[str] | None = None
    default_budget: int | None = None


class SignupIn(ProfileIn):
    email: str
    password: str


class LoginIn(BaseModel):
    email: str
    password: str


class EvalProfileIn(BaseModel):
    diet: str = "nonveg"
    allergens: list[str] = Field(default_factory=list)
    city: str = "Bengaluru"
    budget: int | None = 500
    address_line: str | None = None


@router.post("/auth/signup", status_code=201)
def signup(body: SignupIn):
    try:
        with session_scope() as db:
            u, token = users.signup(db, body.email, body.password, body.model_dump(exclude={"email", "password"}))
            return {"token": token, "user": users.profile_public(u)}
    except CommerceError as e:
        return error_response(e)


@router.post("/auth/login")
def login(body: LoginIn):
    try:
        with session_scope() as db:
            u, token = users.login(db, body.email, body.password)
            return {"token": token, "user": users.profile_public(u)}
    except CommerceError as e:
        return error_response(e)


@router.post("/auth/logout")
def logout(user: AuthedUser = Depends(require_user)):
    with session_scope() as db:
        revoke_token(db, user.token)
    return {"ok": True}


@router.get("/me")
def me(user: AuthedUser = Depends(require_user)):
    return run_for(user, lambda db, u: users.profile_public(u))


@router.put("/me")
def update_me(body: ProfileIn, user: AuthedUser = Depends(require_user)):
    def work(db, u):
        users.apply_profile(u, body.model_dump(exclude_none=True))
        db.flush()
        return users.profile_public(u)

    try:
        return run_for(user, work)
    except CommerceError as e:
        return error_response(e)


@router.get("/me/usual")
def my_usual(user: AuthedUser = Depends(require_user)):
    return {"usual": run_for(user, commerce.usual_order)}


@router.post("/eval/token")
def eval_token(body: EvalProfileIn):
    """Create a fresh user with the given profile and return a bearer token usable at /mcp."""
    if not settings.eval_token_enabled:
        raise HTTPException(404)
    try:
        with session_scope() as db:
            u, token = users.create_eval_user(db, body.model_dump(exclude_none=True))
            return {"token": token, "user_id": u.id, "profile": users.profile_public(u)}
    except CommerceError as e:
        return error_response(e)


# ---------------------------------------------------------------------------------------------
# commerce
# ---------------------------------------------------------------------------------------------


def _wrap(user: AuthedUser, fn, *args, **kwargs):
    try:
        return run_for(user, fn, *args, **kwargs)
    except CommerceError as e:
        return error_response(e)


@router.get("/restaurants")
def restaurants(
    user: AuthedUser = Depends(require_user),
    query: str | None = None,
    cuisine: str | None = None,
    city: str | None = None,
    veg_only: bool | None = None,
    max_price: int | None = None,
    min_rating: float | None = None,
    max_eta_minutes: int | None = None,
    min_spice: int | None = Query(default=None, ge=1, le=5),
    max_spice: int | None = Query(default=None, ge=1, le=5),
    exclude_allergens: str | None = Query(default=None, description="comma-separated"),
    include_closed: bool = False,
    sort: str = "relevance",
    limit: int = Query(default=10, ge=1, le=25),
):
    ex = [a for a in (exclude_allergens or "").split(",") if a.strip()]
    return _wrap(user, commerce.search_restaurants, query=query, cuisine=cuisine, city=city, veg_only=veg_only,
                 max_price=max_price, min_rating=min_rating, max_eta_minutes=max_eta_minutes, min_spice=min_spice,
                 max_spice=max_spice, exclude_allergens=ex, include_closed=include_closed, sort=sort, limit=limit)


@router.get("/restaurants/{restaurant_id}/menu")
def menu(restaurant_id: str, user: AuthedUser = Depends(require_user), veg_only: bool | None = None,
         max_price: int | None = None, only_safe: bool = False):
    return _wrap(user, commerce.get_menu, restaurant_id, veg_only=veg_only, max_price=max_price, only_safe=only_safe)


class CartItemIn(BaseModel):
    dish_id: str
    quantity: int = Field(default=1, ge=0, le=50)
    mode: str = "add"
    replace_cart: bool = False


@router.get("/cart")
def get_cart(user: AuthedUser = Depends(require_user)):
    return _wrap(user, commerce.view_cart)


@router.post("/cart/items")
def cart_add(body: CartItemIn, user: AuthedUser = Depends(require_user)):
    return _wrap(user, commerce.add_to_cart, body.dish_id, quantity=body.quantity, mode=body.mode,
                 replace_cart=body.replace_cart)


@router.delete("/cart")
def cart_clear(user: AuthedUser = Depends(require_user)):
    return _wrap(user, commerce.clear_cart)


class PlaceIn(BaseModel):
    confirmation_id: str
    high_value_token: str | None = None


@router.post("/orders/preview")
def orders_preview(user: AuthedUser = Depends(require_user)):
    return _wrap(user, commerce.preview_order)


@router.post("/orders")
def orders_place(body: PlaceIn, user: AuthedUser = Depends(require_user)):
    return _wrap(user, commerce.place_order, body.confirmation_id, high_value_token=body.high_value_token)


@router.get("/orders")
def orders_list(user: AuthedUser = Depends(require_user)):
    return {"orders": run_for(user, commerce.list_orders)}


@router.get("/orders/{order_id}")
def orders_get(order_id: str, user: AuthedUser = Depends(require_user)):
    return _wrap(user, commerce.track_order, order_id)


class CancelIn(BaseModel):
    reason: str | None = None


@router.post("/orders/{order_id}/cancel")
def orders_cancel(order_id: str, body: CancelIn | None = None, user: AuthedUser = Depends(require_user)):
    return _wrap(user, commerce.cancel_order, order_id, body.reason if body else None)


@router.get("/events")
async def events(request: Request, user: AuthedUser = Depends(require_user)):
    """Server-Sent Events: live order status changes for this user."""
    q = simulator.subscribe(user.id)

    async def stream():
        try:
            yield "event: ready\ndata: {}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    item = await asyncio.wait_for(q.get(), timeout=15)
                    yield f"event: order_status\ndata: {json.dumps(item)}\n\n"
                except TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            simulator.unsubscribe(user.id, q)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
