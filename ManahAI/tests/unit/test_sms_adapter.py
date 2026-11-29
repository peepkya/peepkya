import json

import pytest

from src.channels.base import Channel
from src.channels.sms import SmsWebhookAdapter, sign_sms_body


def test_sms_signature_authenticates_and_normalizes_to_opaque_reference() -> None:
    body = json.dumps(
        {
            "event_id": "sms-event-1",
            "from": "+19990000000",
            "timestamp": "2026-11-28T12:00:00+00:00",
            "text": "Help",
        }
    ).encode()
    adapter = SmsWebhookAdapter(signing_secret="secret")

    message = adapter.normalize(body=body, signature=sign_sms_body(body, "secret"))

    assert message.channel is Channel.SMS
    assert message.text == "Help"
    assert message.caregiver_reference != "+19990000000"


def test_sms_adapter_rejects_bad_signature() -> None:
    adapter = SmsWebhookAdapter(signing_secret="secret")

    with pytest.raises(ValueError, match="signature"):
        adapter.normalize(body=b"{}", signature="bad")


def test_sms_adapter_rejects_naive_timestamp() -> None:
    body = json.dumps(
        {
            "event_id": "sms-event-1",
            "from": "+19990000000",
            "timestamp": "2026-11-28T12:00:00",
            "text": "Help",
        }
    ).encode()
    adapter = SmsWebhookAdapter(signing_secret="secret")

    with pytest.raises(ValueError, match="timezone"):
        adapter.normalize(body=body, signature=sign_sms_body(body, "secret"))
