"""Providers for tests and development (SEC-V1-04, design section 11.2).

Both providers have a provider id with the prefix "dev-", so production never
approves them (require_production_notification_provider refuses that prefix
first, also when it is listed).

SyntheticNotificationProvider records every message in memory, for tests and
for a local script that must read a link. The messages live in the instance:
there is no module level state, so two instances never share a message and a
test builds its own and injects it. It can be told to fail, to test the
delivery failure path.

DevelopmentNotificationProvider delivers nothing. It only logs the fixed kind
of the message. It never logs a token, a link, an address or a message text,
so a development log cannot be used to take over an account.
"""

import logging
from dataclasses import dataclass
from dataclasses import field

from carelog.notifications.provider import LifecycleNotification
from carelog.notifications.provider import NotificationUnavailableError
from carelog.notifications.templates import RenderedMessage
from carelog.notifications.templates import render_message

SYNTHETIC_PROVIDER_ID = "dev-synthetic"
DEVELOPMENT_PROVIDER_ID = "dev-log"

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class SentMessage:
    """A message that the synthetic provider recorded.

    The address, the token and the text are not in the repr. A test reads
    them from the fields.
    """

    kind: str
    recipient: str = field(repr=False)
    link_token: str | None = field(repr=False)
    message: RenderedMessage = field(repr=False)


class SyntheticNotificationProvider:
    """An in-memory provider. Every instance has its own list of messages."""

    provider_id = SYNTHETIC_PROVIDER_ID

    def __init__(self) -> None:
        self._messages = []
        self._failing = False

    def set_failing(self, failing: bool) -> None:
        """Make every following send fail (True) or work again (False)."""
        if type(failing) is not bool:
            raise TypeError("failing must be a bool")
        self._failing = failing

    @property
    def messages(self) -> tuple:
        """Return the recorded messages, oldest first, as a new tuple."""
        return tuple(self._messages)

    def send(self, notification: LifecycleNotification) -> None:
        """Record the message, or raise NotificationUnavailableError."""
        if type(notification) is not LifecycleNotification:
            raise TypeError("invalid notification")
        if self._failing:
            raise NotificationUnavailableError()
        rendered = render_message(notification)
        self._messages.append(
            SentMessage(
                kind=notification.kind,
                recipient=notification.recipient,
                link_token=notification.link_token,
                message=rendered,
            )
        )

    def __repr__(self) -> str:
        # Nothing of the messages is shown.
        return "SyntheticNotificationProvider(<hidden>)"


class DevelopmentNotificationProvider:
    """A provider that delivers nothing and logs only the fixed kind."""

    provider_id = DEVELOPMENT_PROVIDER_ID

    def send(self, notification: LifecycleNotification) -> None:
        if type(notification) is not LifecycleNotification:
            raise TypeError("invalid notification")
        LOGGER.info("Notification not delivered by the development provider: %s", notification.kind)

    def __repr__(self) -> str:
        return "DevelopmentNotificationProvider(<hidden>)"
