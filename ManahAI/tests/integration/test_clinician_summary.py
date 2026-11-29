import asyncio
import time
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.engine import URL

from src.api.reports import create_report_router
from src.api.web import SignedCaregiverSessions
from src.channels.base import DeliveryResult, DeliveryStatus
from src.core.database import build_engine, build_session_factory, create_schema_for_tests
from src.models.db import CaregiverRecord
from src.services.action_approval import ActionApprovalService
from src.services.incident_summary import IncidentSummary
from src.services.incidents import ConfirmedIncident


class FakeSummaryProvider:
    def __init__(self) -> None:
        self.recipient_id = uuid4()
        now = datetime.now(timezone.utc)
        self.summary = IncidentSummary(
            generated_at=now,
            incidents=(
                ConfirmedIncident(
                    id=uuid4(),
                    recipient_id=self.recipient_id,
                    crisis_session_id=uuid4(),
                    duration_minutes=10,
                    suspected_trigger="Missed sleep",
                    effective_action="Quiet company helped",
                    occurred_at=now,
                    confirmed_at=now,
                ),
            ),
            patterns=(),
        )

    async def get_summary(self, *, caregiver_id, recipient_id):
        assert recipient_id == self.recipient_id
        return self.summary


class FakeFamilySender:
    def __init__(self) -> None:
        self.messages = []

    async def send(self, *, message):
        self.messages.append(message)
        return DeliveryResult(status=DeliveryStatus.QUEUED)


def _client(database_path):
    engine = build_engine(
        URL.create(
            "sqlite+aiosqlite",
            database=str(database_path),
        ).render_as_string(hide_password=False)
    )
    asyncio.run(create_schema_for_tests(engine))
    asyncio.run(engine.dispose())
    sessions = build_session_factory(engine)
    caregiver_id = uuid4()
    async def create_caregiver():
        async with sessions() as session:
            session.add(
                CaregiverRecord(
                    id=caregiver_id,
                    phone_hash="caregiver-report-hash",
                    encrypted_phone=b"encrypted",
                    region_code="IN-MH",
                )
            )
            await session.commit()
    asyncio.run(create_caregiver())

    caregiver_sessions = SignedCaregiverSessions(b"r" * 32)
    token = caregiver_sessions.issue(
        caregiver_id=caregiver_id,
        region="IN-MH",
        expires_at=int(time.time()) + 600,
    )
    provider = FakeSummaryProvider()
    sender = FakeFamilySender()
    app = FastAPI()
    app.include_router(
        create_report_router(
            caregiver_sessions=caregiver_sessions,
            summary_provider=provider,
            sessions=sessions,
            approval_service=ActionApprovalService(digest_key=b"a" * 32),
            family_sender=sender,
        )
    )
    client = TestClient(app)
    client.cookies.set(SignedCaregiverSessions.COOKIE_NAME, token)
    return client, caregiver_sessions, provider, sender


def test_summary_preview_and_download_are_caregiver_authenticated(tmp_path) -> None:
    client, _, provider, _ = _client(tmp_path / "summary-preview.db")

    preview = client.get(
        "/reports/clinician-summary",
        params={"recipient_id": str(provider.recipient_id)},
    )
    download = client.get(
        "/reports/clinician-summary/download",
        params={"recipient_id": str(provider.recipient_id)},
    )

    assert preview.status_code == 200
    assert "Caregiver-reported incident summary" in preview.json()["summary"]
    assert download.status_code == 200
    assert download.headers["content-disposition"].startswith("attachment;")
    assert "Missed sleep" in download.text


def test_family_share_requires_csrf_confirmation_and_exact_approved_content(tmp_path) -> None:
    client, caregiver_sessions, provider, sender = _client(tmp_path / "summary-share.db")
    csrf_token = caregiver_sessions.csrf_token(
        client.cookies.get(SignedCaregiverSessions.COOKIE_NAME)
    )
    approval_response = client.post(
        "/reports/clinician-summary/approval",
        json={
            "recipient_id": str(provider.recipient_id),
            "family_recipient": "family-contact-opaque",
        },
        headers={"x-csrf-token": csrf_token},
    )
    approval = approval_response.json()
    send_body = {
        "approval_id": approval["approval_id"],
        "family_recipient": approval["family_recipient"],
        "exact_content": approval["exact_content"],
        "channel": "whatsapp",
    }

    no_csrf = client.post("/reports/clinician-summary/send", json=send_body)
    changed = dict(send_body)
    changed["exact_content"] += " changed"
    changed_content = client.post(
        "/reports/clinician-summary/send",
        json=changed,
        headers={"x-csrf-token": csrf_token},
    )
    sent = client.post(
        "/reports/clinician-summary/send",
        json=send_body,
        headers={"x-csrf-token": csrf_token},
    )
    replay = client.post(
        "/reports/clinician-summary/send",
        json=send_body,
        headers={"x-csrf-token": csrf_token},
    )

    assert approval_response.status_code == 200
    assert no_csrf.status_code == 403
    assert changed_content.status_code == 403
    assert sent.status_code == 200
    assert sent.json() == {"status": "queued"}
    assert replay.status_code == 403
    assert len(sender.messages) == 1
