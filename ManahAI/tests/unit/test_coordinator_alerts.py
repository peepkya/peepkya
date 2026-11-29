import httpx
import pytest

from src.agents.safety_guard import RiskCategory
from src.services.coordinator_alerts import AlertOutcome, HttpCoordinatorAlerter


def test_coordinator_alert_reports_accepted_delivery_without_message_content() -> None:
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(202)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    alerter = HttpCoordinatorAlerter(
        url="https://coordinator.example.test/alerts",
        token="test-token",
        client=client,
    )

    outcome = alerter.alert(
        region="IN-MH",
        categories=(RiskCategory.SELF_HARM, RiskCategory.SUICIDAL_IDEATION),
    )

    assert outcome is AlertOutcome.SENT
    assert requests[0].headers["authorization"] == "Bearer test-token"
    assert requests[0].content == (
        b'{"region":"IN-MH","risk_categories":["self_harm","suicidal_ideation"]}'
    )


def test_coordinator_alert_reports_provider_failure() -> None:
    client = httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(503))
    )
    alerter = HttpCoordinatorAlerter(
        url="https://coordinator.example.test/alerts",
        token="test-token",
        client=client,
    )

    assert alerter.alert(
        region="IN-MH",
        categories=(RiskCategory.VIOLENCE,),
    ) is AlertOutcome.FAILED


def test_coordinator_rejects_non_https_endpoint() -> None:
    alerter = HttpCoordinatorAlerter(
        url="http://coordinator.example.test/alerts",
        token="test-token",
        client=httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200))),
    )

    with pytest.raises(ValueError, match="HTTPS"):
        alerter.alert(region="IN-MH", categories=(RiskCategory.VIOLENCE,))


def test_unconfigured_coordinator_is_not_reported_as_sent() -> None:
    alerter = HttpCoordinatorAlerter(url=None, token=None)

    assert alerter.alert(
        region="IN-MH",
        categories=(RiskCategory.SELF_HARM,),
    ) is AlertOutcome.NOT_CONFIGURED
