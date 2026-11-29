import pytest

from tests.fakes.channel_clients import FakeChannelClient


@pytest.fixture
def fake_channel_client() -> FakeChannelClient:
    return FakeChannelClient()
