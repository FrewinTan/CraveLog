"""Supabase-managed accounts; browser tokens stay in HttpOnly cookies."""

import base64
import hashlib
import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

router = APIRouter(prefix="/api/auth")
ACCESS_COOKIE = "cravelog_access"
REFRESH_COOKIE = "cravelog_refresh"
PKCE_COOKIE = "cravelog_pkce"
COOKIE_AGE = 60 * 60 * 24 * 7


class EmailRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: Annotated[str, Field(min_length=3, max_length=254)]

    @field_validator("email")
    @classmethod
    def email_address(cls, value):
        import re

        value = value.strip().lower()
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
            raise ValueError("Enter a valid email address.")
        return value


class Credentials(EmailRequest):
    password: Annotated[str, Field(min_length=1, max_length=128)]


class Registration(Credentials):
    name: Annotated[str, Field(min_length=1, max_length=80)]

    @field_validator("name")
    @classmethod
    def display_name(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("Enter your name.")
        return value

    @field_validator("password")
    @classmethod
    def strong_password(cls, value):
        if len(value) < 12:
            raise ValueError("Use at least 12 characters for your password.")
        return value


class CodeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: Annotated[str, Field(min_length=1, max_length=2048)]


class PasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: Annotated[str, Field(min_length=12, max_length=128)]


def provider(request):
    return request.app.state.supabase


def public_user(row):
    metadata = row.get("user_metadata") or {}
    return {
        "id": row["id"],
        "email": row.get("email", ""),
        "name": str(
            metadata.get("name") or row.get("email", "Food lover").split("@")[0]
        )[:80],
        "created_at": row.get("created_at", ""),
    }


def cookie(request, response, name, value, max_age=COOKIE_AGE):
    response.set_cookie(
        name,
        value,
        max_age=max_age,
        httponly=True,
        secure=provider(request).settings.secure_cookies,
        samesite="lax",
        path="/api",
    )


def set_session(request, response, session):
    if not session.get("access_token") or not session.get("refresh_token"):
        raise HTTPException(
            503, "Supabase did not return a sign-in session. Please try signing in."
        )
    cookie(request, response, ACCESS_COOKIE, session["access_token"])
    cookie(request, response, REFRESH_COOKIE, session["refresh_token"])
    request.state.access_token = session["access_token"]
    if isinstance(session.get("user"), dict):
        provider(request).verified_users.put(session["access_token"], public_user(session["user"]))


def current_user(request: Request, response: Response):
    access = request.cookies.get(ACCESS_COOKIE)
    refresh = request.cookies.get(REFRESH_COOKIE)
    if access:
        cached = provider(request).verified_users.get(access)
        if cached is not None:
            request.state.access_token = access
            return cached
        try:
            user = provider(request).request("GET", "/auth/v1/user", token=access)
            request.state.access_token = access
            verified = public_user(user)
            provider(request).verified_users.put(access, verified)
            return verified
        except HTTPException as exc:
            if exc.status_code != 401:
                raise
    if not refresh:
        raise HTTPException(401, "Please sign in to your account.")
    session = provider(request).request(
        "POST",
        "/auth/v1/token",
        body={"refresh_token": refresh},
        params={"grant_type": "refresh_token"},
    )
    set_session(request, response, session)
    # Preserve rotated cookies even if the route subsequently returns a 404/409.
    request.state.refreshed_cookies = [
        (key, value) for key, value in response.raw_headers if key == b"set-cookie"
    ]
    return public_user(session["user"])


def pkce(request, response):
    verifier = secrets.token_urlsafe(48)
    cookie(request, response, PKCE_COOKIE, verifier, max_age=3600)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    return {"code_challenge": challenge, "code_challenge_method": "s256"}


@router.post("/register", status_code=201)
def register(body: Registration, request: Request, response: Response):
    data = provider(request).request(
        "POST",
        "/auth/v1/signup",
        body={
            "email": body.email,
            "password": body.password,
            "data": {"name": body.name},
            **pkce(request, response),
        },
        params={"redirect_to": provider(request).settings.site_url + "/"},
    )
    if data.get("access_token"):
        set_session(request, response, data)
        return {"user": public_user(data["user"]), "confirmation_required": False}
    return {"user": None, "confirmation_required": True}


@router.post("/login")
def login(body: Credentials, request: Request, response: Response):
    session = provider(request).request(
        "POST",
        "/auth/v1/token",
        body={"email": body.email, "password": body.password},
        params={"grant_type": "password"},
    )
    set_session(request, response, session)
    return public_user(session["user"])


@router.post("/callback")
def callback(body: CodeRequest, request: Request, response: Response):
    verifier = request.cookies.get(PKCE_COOKIE)
    if not verifier:
        raise HTTPException(
            400,
            "Open the email link in the same browser where you requested it, or sign in after confirming your email.",
        )
    data = provider(request).request(
        "POST",
        "/auth/v1/token",
        body={"auth_code": body.code, "code_verifier": verifier},
        params={"grant_type": "pkce"},
    )
    set_session(request, response, data)
    response.delete_cookie(PKCE_COOKIE, path="/api")
    return public_user(data["user"])


@router.post("/recover")
def recover(body: EmailRequest, request: Request, response: Response):
    provider(request).request(
        "POST",
        "/auth/v1/recover",
        body={"email": body.email, **pkce(request, response)},
        params={"redirect_to": provider(request).settings.site_url + "/?reset=1"},
    )
    return {
        "message": "If an account exists, a password reset link has been sent. Open it in this browser."
    }


@router.post("/password")
def password(body: PasswordRequest, request: Request, user=Depends(current_user)):
    provider(request).request(
        "PUT",
        "/auth/v1/user",
        token=request.state.access_token,
        body={"password": body.password},
    )
    return {"message": "Password updated."}


@router.get("/me")
def me(user=Depends(current_user)):
    return user


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response):
    try:
        current_user(request, response)
        provider(request).request(
            "POST",
            "/auth/v1/logout",
            token=request.state.access_token,
            params={"scope": "local"},
        )
    except HTTPException as exc:
        if exc.status_code != 401:
            raise
    provider(request).verified_users.discard(request.cookies.get(ACCESS_COOKIE))
    provider(request).verified_users.discard(getattr(request.state, "access_token", None))
    # A refresh during logout must not emit both a live and an expired cookie.
    response.raw_headers[:] = [
        (key, value) for key, value in response.raw_headers if key != b"set-cookie"
    ]
    for name in (ACCESS_COOKIE, REFRESH_COOKIE, PKCE_COOKIE, "cravelog_session"):
        response.delete_cookie(name, path="/api")
    request.state.refreshed_cookies = []


class ProfileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, Field(min_length=1, max_length=80)]

    @field_validator("name")
    @classmethod
    def clean_name(cls, value):
        if not value.strip():
            raise ValueError("Enter your name.")
        return value.strip()


@router.post("/profile")
def update_profile(body: ProfileRequest, request: Request, user=Depends(current_user)):
    raise HTTPException(status_code=403, detail="Your username is permanent and can’t be changed.")
