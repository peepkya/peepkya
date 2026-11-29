import time
from uuid import uuid4

from src.api.web import SignedCaregiverSessions


def test_signed_session_round_trip_and_tamper_rejection() -> None:
    sessions = SignedCaregiverSessions(b"s" * 32)
    token = sessions.issue(
        caregiver_id=uuid4(),
        region="IN-MH",
        expires_at=int(time.time()) + 600,
    )

    identity = sessions.verify(token)

    assert identity is not None
    assert identity.region == "IN-MH"
    assert sessions.verify(token + "tampered") is None


def test_expired_session_is_rejected() -> None:
    sessions = SignedCaregiverSessions(b"s" * 32)
    current_time = int(time.time())
    token = sessions.issue(
        caregiver_id=uuid4(),
        region="IN-MH",
        expires_at=current_time + 600,
    )

    assert sessions.verify(token, now=current_time + 600) is None
