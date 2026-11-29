from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs
from uuid import UUID

from jinja2 import Environment, FileSystemLoader, select_autoescape
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from src.agents.crisis_flow import CrisisResponse
from src.models.crisis import VerifiedHelpline
from src.services.crisis_requests import CrisisRequestHandler

_TEMPLATE_ENV = Environment(
    loader=FileSystemLoader(Path(__file__).resolve().parents[2] / "web" / "templates"),
    autoescape=select_autoescape(("html", "xml")),
)


@dataclass(frozen=True)
class CaregiverSession:
    caregiver_id: UUID
    region: str
    expires_at: int


class SignedCaregiverSessions:
    """Validates short-lived server-issued, signed caregiver session cookies."""

    COOKIE_NAME = "caregiver_session"

    def __init__(self, signing_key: bytes) -> None:
        if len(signing_key) < 32:
            raise ValueError("Caregiver session signing key must contain at least 32 bytes.")
        self._key = signing_key

    def issue(
        self,
        *,
        caregiver_id: UUID,
        region: str,
        expires_at: int,
    ) -> str:
        if not region.strip() or expires_at <= int(time.time()):
            raise ValueError("Session requires a region and a future expiry.")
        payload = _b64encode(
            json.dumps(
                {
                    "caregiver_id": str(caregiver_id),
                    "region": region,
                    "expires_at": expires_at,
                },
                separators=(",", ":"),
                sort_keys=True,
            ).encode()
        )
        signature = self._signature(payload)
        return f"{payload}.{signature}"

    def verify(self, token: str, *, now: int | None = None) -> CaregiverSession | None:
        try:
            payload, supplied_signature = token.split(".", maxsplit=1)
            expected_signature = self._signature(payload)
            if not hmac.compare_digest(supplied_signature, expected_signature):
                return None
            decoded = json.loads(_b64decode(payload))
            caregiver_id = UUID(decoded["caregiver_id"])
            region = decoded["region"]
            expires_at = decoded["expires_at"]
            current_time = int(time.time()) if now is None else now
            if (
                not isinstance(region, str)
                or not region.strip()
                or not isinstance(expires_at, int)
                or expires_at <= current_time
            ):
                return None
            return CaregiverSession(caregiver_id, region, expires_at)
        except (ValueError, KeyError, TypeError, json.JSONDecodeError):
            return None

    def csrf_token(self, session_cookie: str) -> str:
        return hmac.new(
            self._key,
            b"csrf:" + session_cookie.encode(),
            hashlib.sha256,
        ).hexdigest()

    def _signature(self, payload: str) -> str:
        return _b64encode(
            hmac.new(self._key, payload.encode(), hashlib.sha256).digest()
        )


def create_web_router(
    *,
    sessions: SignedCaregiverSessions,
    handler: CrisisRequestHandler,
) -> APIRouter:
    router = APIRouter(tags=["web"])

    @router.get("/", response_class=HTMLResponse)
    async def crisis_page(request: Request) -> HTMLResponse:
        session_cookie = request.cookies.get(SignedCaregiverSessions.COOKIE_NAME, "")
        identity = sessions.verify(session_cookie)
        if identity is None:
            return HTMLResponse(
                _render_page(needs_session=True),
                status_code=401,
            )
        return HTMLResponse(
            _render_page(csrf_token=sessions.csrf_token(session_cookie))
        )

    @router.post("/crisis", response_class=HTMLResponse)
    async def submit_crisis(request: Request) -> HTMLResponse:
        session_cookie = request.cookies.get(SignedCaregiverSessions.COOKIE_NAME, "")
        identity = sessions.verify(session_cookie)
        if identity is None:
            raise HTTPException(status_code=401, detail="A valid caregiver session is required.")
        body = await request.body()
        if len(body) > 16_384:
            raise HTTPException(status_code=413, detail="Message is too large.")
        try:
            values = parse_qs(body.decode("utf-8"), strict_parsing=True)
            message = values["message"][0].strip()
            supplied_csrf = values["csrf_token"][0]
        except (UnicodeDecodeError, KeyError, IndexError, ValueError) as error:
            raise HTTPException(status_code=400, detail="Invalid crisis request.") from error
        if not hmac.compare_digest(supplied_csrf, sessions.csrf_token(session_cookie)):
            raise HTTPException(status_code=403, detail="Request confirmation failed.")
        if not message or len(message) > 4000:
            raise HTTPException(status_code=400, detail="Enter a brief crisis message.")

        response: CrisisResponse = handler.handle(
            caregiver_id=identity.caregiver_id,
            message=message,
        )
        return HTMLResponse(
            _render_page(
                support_text=response.text,
                helplines=response.helplines,
                csrf_token=sessions.csrf_token(session_cookie),
            )
        )

    return router


def _render_page(
    *,
    csrf_token: str | None = None,
    support_text: str | None = None,
    helplines: tuple[VerifiedHelpline, ...] = (),
    needs_session: bool = False,
) -> str:
    return _TEMPLATE_ENV.get_template("crisis.html").render(
        csrf_token=csrf_token,
        support_text=support_text,
        helplines=helplines,
        needs_session=needs_session,
    )


def _b64encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _b64decode(value: str) -> bytes:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise ValueError("Invalid signed session encoding.")
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
