"""Sign-in, the current account, and the driver's push token."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app import auth, tokens
from app.dependencies import DispatchContainer, get_container

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


class LoginBody(BaseModel):
    username: str
    password: str


class PushTokenBody(BaseModel):
    push_token: str


async def _account(user: dict[str, Any], c: DispatchContainer) -> dict[str, Any]:
    ambulance = await c.repo.get_ambulance(user["ambulance_id"]) if user.get("ambulance_id") else None
    return {
        "username": user["username"],
        "role": user["role"],
        "ambulance": ambulance.model_dump(mode="json") if ambulance else None,
    }


@router.post("/login")
async def login(body: LoginBody, c: DispatchContainer = Depends(get_container)) -> dict[str, Any]:
    name = body.username.strip().lower()
    if auth.too_many_attempts(name):
        raise HTTPException(status_code=429, detail="Too many wrong passwords. Wait five minutes.")
    user = await c.repo.get_user(name)
    if not user or not auth.password_matches(body.password, user["password_hash"]):
        auth.record_failure(name)
        raise HTTPException(status_code=401, detail="Wrong name or password")
    ttl = auth.DRIVER_TTL_S if user["role"] == "driver" else auth.STAFF_TTL_S
    token = tokens.issue({"sub": name, "role": user["role"]}, c.settings.auth_secret, ttl)
    return {"token": token, **await _account(user, c)}


@router.get("/me")
async def me(request: Request, c: DispatchContainer = Depends(get_container)) -> dict[str, Any]:
    return await _account(request.state.principal, c)


@router.post("/push-token")
async def push_token(
    body: PushTokenBody, request: Request, c: DispatchContainer = Depends(get_container)
) -> dict[str, str]:
    await c.repo.set_push_token(request.state.principal["username"], body.push_token)
    return {"status": "saved"}
