"""Server-side client for Supabase Auth and its user-scoped Data API."""

import os
import logging
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException

from .session_cache import VerifiedUsers

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Settings:
    url: str
    key: str
    site_url: str
    secure_cookies: bool

    @classmethod
    def from_env(cls):
        url = os.getenv("SUPABASE_URL", "").rstrip("/")
        key = os.getenv("SUPABASE_PUBLISHABLE_KEY", "")
        site = os.getenv("CRAVELOG_SITE_URL", "http://127.0.0.1:5173").rstrip("/")
        secure = (
            bool(os.getenv("VERCEL"))
            or os.getenv("CRAVELOG_SECURE_COOKIES") == "1"
            or site.startswith("https://")
        )
        return cls(url, key, site, secure)

    def require(self):
        if not self.url or not self.key or "YOUR_" in self.url or "YOUR_" in self.key:
            raise HTTPException(
                503,
                "Supabase is not configured. Set SUPABASE_URL and SUPABASE_PUBLISHABLE_KEY in the server environment.",
            )
        for value in (self.url, self.site_url):
            parsed = urlsplit(value)
            local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
            if (
                not parsed.hostname
                or parsed.username
                or parsed.password
                or parsed.query
                or parsed.fragment
                or parsed.path not in {"", "/"}
                or (
                    parsed.scheme != "https"
                    and not (
                        parsed.scheme == "http" and local and not os.getenv("VERCEL")
                    )
                )
            ):
                raise HTTPException(
                    503,
                    "Supabase and site URLs must use HTTPS outside local development.",
                )
        if self.key.startswith("sb_secret_"):
            raise HTTPException(
                503, "Use the Supabase publishable key, not a secret key."
            )
        if self.key.startswith("eyJ"):
            import base64
            import json

            try:
                payload = self.key.split(".")[1]
                claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
                if not isinstance(claims, dict) or claims.get("role") != "anon":
                    raise ValueError
            except (ValueError, IndexError):
                raise HTTPException(
                    503, "Use a Supabase publishable or legacy anon key."
                )


class Supabase:
    def __init__(self, settings, http=None):
        self.settings = settings
        self.verified_users = VerifiedUsers()
        self.http = http or httpx.Client(timeout=20, follow_redirects=False)

    def request(self, method, path, *, token=None, body=None, params=None):
        self.settings.require()
        headers = {"apikey": self.settings.key}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            response = self.http.request(
                method,
                self.settings.url + path,
                headers=headers,
                json=body,
                params=params,
            )
        except httpx.HTTPError:
            raise HTTPException(
                503, "Supabase could not be reached. Please try again."
            ) from None
        if response.status_code >= 500:
            raise HTTPException(
                503, "Supabase is temporarily unavailable. Please try again."
            )
        if response.status_code == 429:
            try:
                payload = response.json()
            except ValueError:
                payload = None
            upstream_code = (payload.get("error_code") or payload.get("code")) if isinstance(payload, dict) else None
            email_limited = upstream_code == "over_email_send_rate_limit"
            code = "over_email_send_rate_limit" if email_limited else "rate_limited"
            message = (
                "The confirmation email limit has been reached. Please wait before trying again, "
                "and check your inbox for an earlier confirmation email."
                if email_limited else
                "Too many account requests. Please wait before trying again."
                if path.startswith("/auth/") else
                "Too many requests. Please wait before trying again."
            )
            # Supabase's email quota can be hourly. Never invent a one-minute reset.
            retry_after = response.headers.get("Retry-After", "")
            retry_headers = {}
            if retry_after.isascii() and retry_after.isdecimal() and len(retry_after) <= 8 and int(retry_after) > 0:
                retry_headers["Retry-After"] = str(int(retry_after))
            logger.warning("Supabase rate limited %s (code=%s)", path, code)
            raise HTTPException(
                429,
                detail={"code": code, "message": message},
                headers=retry_headers,
            )
        if response.status_code == 204:
            return None
        try:
            data = response.json()
        except ValueError:
            raise HTTPException(
                503, "Supabase returned an unexpected response. Please try again."
            ) from None
        if not response.is_success:
            code = (
                (data.get("error_code") or data.get("code"))
                if isinstance(data, dict)
                else None
            )
            if path.startswith("/auth/"):
                if code == "email_not_confirmed":
                    raise HTTPException(
                        403, "Confirm your email address before signing in."
                    )
                if code == "weak_password":
                    raise HTTPException(
                        422, "Choose a stronger password of at least 12 characters."
                    )
                if (
                    path.endswith("/user")
                    or path.endswith("/logout")
                    or "grant_type" in (params or {})
                ):
                    raise HTTPException(
                        401,
                        "Email, password or sign-in session is invalid. Please sign in again.",
                    )
                raise HTTPException(
                    400,
                    "Unable to complete this account request. Check your details and try again.",
                )
            if response.status_code == 401:
                raise HTTPException(
                    401, "Your session has ended. Please sign in again."
                )
            if code == "CL404":
                raise LookupError("Post not found.")
            if code == "CL409":
                raise ValueError(
                    "The review is no longer available or contains invalid food candidates. Reopen the submission and try again."
                )
            raise HTTPException(
                503,
                "The food database is unavailable. Check that backend/supabase/schema/schema.sql has been run in your project.",
            )
        return data
