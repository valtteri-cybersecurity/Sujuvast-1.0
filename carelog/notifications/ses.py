"""Amazon SES notification adapter for the lifecycle provider contract.

The adapter is deliberately not approved by the production provider allowlist
in ``carelog.notifications.provider``. Trusted deployment wiring must inject a
configured SES client and the reviewed sender identity before that allowlist
can be changed.

Only the rendered plain-text message is passed to SES. The provider never
logs, queues or returns the recipient, invitation token or link. Delivery is
one attempt; the lifecycle notifier converts every provider failure into its
existing safe ``False`` result.
"""

from carelog.notifications.provider import LifecycleNotification
from carelog.notifications.provider import NotificationUnavailableError
from carelog.notifications.provider import is_valid_recipient
from carelog.notifications.templates import render_message

SES_PROVIDER_ID = "ses-v1"
SES_ERROR = "SES notification delivery is unavailable"
SES_ARGUMENT_ERROR = "invalid SES notification provider argument"
MAX_CONFIGURATION_SET_NAME_LENGTH = 128


class SesNotificationProvider:
    """Send one lifecycle message through an injected Amazon SES client.

    The client is trusted runtime wiring. It must expose only the SES
    ``send_email`` operation used here; credentials and region selection stay
    in the deployment client factory and never enter this adapter.
    """

    provider_id = SES_PROVIDER_ID

    __slots__ = ("_client", "_sender", "_configuration_set_name")

    def __init__(
        self,
        client: object,
        *,
        sender: object,
        configuration_set_name: object | None = None,
    ) -> None:
        if not callable(getattr(client, "send_email", None)):
            raise TypeError(SES_ARGUMENT_ERROR)
        if not is_valid_recipient(sender):
            raise ValueError(SES_ARGUMENT_ERROR)
        if configuration_set_name is not None:
            if not _is_valid_configuration_set_name(configuration_set_name):
                raise ValueError(SES_ARGUMENT_ERROR)

        object.__setattr__(self, "_client", client)
        object.__setattr__(self, "_sender", sender)
        object.__setattr__(self, "_configuration_set_name", configuration_set_name)

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("an SES provider cannot be changed")

    def __delattr__(self, name: str) -> None:
        raise AttributeError("an SES provider cannot be changed")

    def __repr__(self) -> str:
        return "SesNotificationProvider(<hidden>)"

    def send(self, notification: LifecycleNotification) -> None:
        """Send the message once, or raise a fixed delivery error."""
        if type(notification) is not LifecycleNotification:
            raise TypeError(SES_ARGUMENT_ERROR)

        failed = False
        try:
            rendered = render_message(notification)
            content = {
                "Simple": {
                    "Subject": {"Data": rendered.subject, "Charset": "UTF-8"},
                    "Body": {"Text": {"Data": rendered.text, "Charset": "UTF-8"}},
                }
            }
            destination = {"ToAddresses": [notification.recipient]}
            arguments = {
                "FromEmailAddress": self._sender,
                "Destination": destination,
                "Content": content,
            }
            if self._configuration_set_name is not None:
                arguments["ConfigurationSetName"] = self._configuration_set_name
            self._client.send_email(**arguments)
        except Exception:
            failed = True

        if failed:
            raise NotificationUnavailableError()


def _is_valid_configuration_set_name(value: object) -> bool:
    if type(value) is not str:
        return False
    if len(value) == 0 or len(value) > MAX_CONFIGURATION_SET_NAME_LENGTH:
        return False
    for character in value:
        if not character.isprintable() or character.isspace():
            return False
    return True
