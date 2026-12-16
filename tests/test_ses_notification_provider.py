from datetime import datetime

import pytest

from carelog.notifications.provider import KIND_INVITATION_BOOTSTRAP
from carelog.notifications.provider import LifecycleNotification
from carelog.notifications.provider import NotificationUnavailableError
from carelog.notifications.ses import SesNotificationProvider


class FakeSesClient:
    def __init__(self):
        self.calls = []

    def send_email(self, **arguments):
        self.calls.append(arguments)


class FailingSesClient:
    def send_email(self, **arguments):
        raise RuntimeError("network detail must not escape")


def make_notification():
    return LifecycleNotification(
        kind=KIND_INVITATION_BOOTSTRAP,
        recipient="owner@example.com",
        link_token="A" * 43,
        organization_name=None,
        expires_at=datetime(2026, 12, 18, 12, 0, 0),
        public_base_url="https://sujuvast.fi",
    )


def test_ses_provider_sends_only_one_plain_text_message():
    client = FakeSesClient()
    provider = SesNotificationProvider(
        client,
        sender="no-reply@sujuvast.fi",
        configuration_set_name="sujuvast-production",
    )

    provider.send(make_notification())

    assert len(client.calls) == 1
    call = client.calls[0]
    assert call["FromEmailAddress"] == "no-reply@sujuvast.fi"
    assert call["Destination"] == {"ToAddresses": ["owner@example.com"]}
    assert call["ConfigurationSetName"] == "sujuvast-production"
    assert "Simple" in call["Content"]
    assert "Text" in call["Content"]["Simple"]["Body"]
    assert "Html" not in call["Content"]["Simple"]["Body"]


def test_ses_provider_hides_delivery_failure():
    provider = SesNotificationProvider(
        FailingSesClient(), sender="no-reply@sujuvast.fi"
    )

    with pytest.raises(NotificationUnavailableError) as error:
        provider.send(make_notification())

    assert str(error.value) == "notification delivery is unavailable"


@pytest.mark.parametrize("sender", ["", "owner@example.com\nBcc: bad@example.com"])
def test_ses_provider_rejects_an_unsafe_sender(sender):
    with pytest.raises((TypeError, ValueError)):
        SesNotificationProvider(FakeSesClient(), sender=sender)
