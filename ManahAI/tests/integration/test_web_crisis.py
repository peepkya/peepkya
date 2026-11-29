import time
from datetime import date
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.agents.crisis_flow import AssessmentStatus, CrisisResponse
from src.api.web import SignedCaregiverSessions, create_web_router
from src.models.crisis import VerifiedHelpline


class FakeCrisisHandler:
    def __init__(self) -> None:
        self.calls = []

    def handle(self, *, caregiver_id, message: str) -> CrisisResponse:
        self.calls.append((caregiver_id, message))
        return CrisisResponse(
            status=AssessmentStatus.UNCERTAIN,
            text="AI assistant, not a human counselor. Are you physically safe?",
        )


def _client():
    sessions = SignedCaregiverSessions(b"w" * 32)
    caregiver_id = uuid4()
    token = sessions.issue(
        caregiver_id=caregiver_id,
        region="IN-MH",
        expires_at=int(time.time()) + 600,
    )
    handler = FakeCrisisHandler()
    app = FastAPI()
    app.include_router(create_web_router(sessions=sessions, handler=handler))
    client = TestClient(app)
    client.cookies.set(SignedCaregiverSessions.COOKIE_NAME, token)
    return client, sessions, caregiver_id, handler, token


def test_low_bandwidth_page_discloses_ai_and_requires_secure_session() -> None:
    sessions = SignedCaregiverSessions(b"w" * 32)
    handler = FakeCrisisHandler()
    app = FastAPI()
    app.include_router(create_web_router(sessions=sessions, handler=handler))

    response = TestClient(app).get("/")

    assert response.status_code == 401
    assert "AI tool" in response.text
    assert "secure caregiver session" in response.text


def test_web_post_requires_csrf_and_uses_authenticated_caregiver() -> None:
    client, sessions, caregiver_id, handler, token = _client()
    csrf_token = sessions.csrf_token(token)

    response = client.post(
        "/crisis",
        content=f"csrf_token={csrf_token}&message=Help%20please",
        headers={"content-type": "application/x-www-form-urlencoded"},
    )

    assert response.status_code == 200
    assert handler.calls == [(caregiver_id, "Help please")]
    assert "AI assistant" in response.text


def test_web_post_rejects_bad_csrf_without_dispatch() -> None:
    client, _, _, handler, _ = _client()

    response = client.post(
        "/crisis",
        content="csrf_token=bad&message=Help",
        headers={"content-type": "application/x-www-form-urlencoded"},
    )

    assert response.status_code == 403
    assert handler.calls == []


def test_web_response_escapes_handler_output() -> None:
    client, sessions, _, handler, token = _client()

    def malicious_response(*, caregiver_id, message):
        return CrisisResponse(
            status=AssessmentStatus.UNCERTAIN,
            text="<script>alert(1)</script>",
        )

    handler.handle = malicious_response
    csrf_token = sessions.csrf_token(token)

    response = client.post(
        "/crisis",
        content=f"csrf_token={csrf_token}&message=Help",
        headers={"content-type": "application/x-www-form-urlencoded"},
    )

    assert response.status_code == 200
    assert "<script>" not in response.text
    assert "&lt;script&gt;" in response.text


def test_verified_emergency_helpline_has_one_tap_call_link() -> None:
    client, sessions, _, handler, token = _client()
    handler.handle = lambda **kwargs: CrisisResponse(
        status=AssessmentStatus.DETECTED,
        text="AI assistant. Contact a verified line.",
        helplines=(
            VerifiedHelpline(
                region="IN-MH",
                name="Verified crisis support",
                phone_number="+919999999999",
                verified=True,
                active=True,
                verified_at=date(2026, 11, 27),
            ),
        ),
    )
    csrf_token = sessions.csrf_token(token)

    response = client.post(
        "/crisis",
        content=f"csrf_token={csrf_token}&message=Help",
        headers={"content-type": "application/x-www-form-urlencoded"},
    )

    assert response.status_code == 200
    assert 'href="tel:+919999999999"' in response.text
