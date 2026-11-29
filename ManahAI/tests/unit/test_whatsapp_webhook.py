import json
from datetime import datetime, timezone

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.webhooks.whatsapp import (
    create_whatsapp_router,
    parse_whatsapp_messages,
    verify_whatsapp_signature,
)
from src.channels.whatsapp import sign_webhook_body
from src.core.config import Settings
from src.core.database import build_engine, build_session_factory, create_schema_for_tests


class RecordingDispatcher:
    def __init__(self) -> None:
        self.messages = []

    async def dispatch(self, session, message) -> None:
        self.messages.append(message)


def _app():
    settings = Settings.from_environment(
        {
            "APP_ENV": "test",
            "WHATSAPP_VERIFY_TOKEN": "verify-token",
            "WHATSAPP_APP_SECRET": "app-secret",
        }
    )
    engine = build_engine("sqlite+aiosqlite:///:memory:")
    import asyncio

    asyncio.run(create_schema_for_tests(engine))
    dispatcher = RecordingDispatcher()
    app = FastAPI()
    app.include_router(
        create_whatsapp_router(
            settings=settings,
            sessions=build_session_factory(engine),
            dispatcher=dispatcher,
        )
    )
    return app, dispatcher


def _payload() -> dict:
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "messages": [
                                {
                                    "from": "19990000000",
                                    "id": "wamid.opaque",
                                    "timestamp": "1795842000",
                                    "type": "text",
                                    "text": {"body": "Help, private crisis text"},
                                }
                            ]
                        }
                    }
                ]
            }
        ],
    }


def test_whatsapp_signature_validation() -> None:
    body = b'{"payload":"value"}'
    signature = sign_webhook_body(body, "secret")

    assert verify_whatsapp_signature(body, signature, "secret")
    assert not verify_whatsapp_signature(body, signature, "different")


def test_parsed_whatsapp_message_uses_hmac_sender_reference() -> None:
    message = parse_whatsapp_messages(_payload(), "key")[0]

    assert message.text == "Help, private crisis text"
    assert message.caregiver_reference != "19990000000"
    assert len(message.caregiver_reference) == 64


def test_whatsapp_get_verification_requires_configured_token() -> None:
    app, _ = _app()
    client = TestClient(app)

    success = client.get(
        "/webhook/whatsapp",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "verify-token",
            "hub.challenge": "challenge",
        },
    )
    rejected = client.get(
        "/webhook/whatsapp",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "wrong",
            "hub.challenge": "challenge",
        },
    )

    assert success.status_code == 200
    assert success.text == "challenge"
    assert rejected.status_code == 403


def test_whatsapp_post_authenticates_deduplicates_and_normalizes() -> None:
    app, dispatcher = _app()
    client = TestClient(app)
    body = json.dumps(_payload()).encode()
    signature = sign_webhook_body(body, "app-secret")

    first = client.post(
        "/webhook/whatsapp",
        content=body,
        headers={"x-hub-signature-256": signature, "content-type": "application/json"},
    )
    second = client.post(
        "/webhook/whatsapp",
        content=body,
        headers={"x-hub-signature-256": signature, "content-type": "application/json"},
    )
    invalid = client.post(
        "/webhook/whatsapp",
        content=body,
        headers={"x-hub-signature-256": "sha256=bad", "content-type": "application/json"},
    )

    assert first.json() == {"accepted": 1}
    assert second.json() == {"accepted": 0}
    assert invalid.status_code == 401
    assert len(dispatcher.messages) == 1
    assert dispatcher.messages[0].channel.value == "whatsapp"
