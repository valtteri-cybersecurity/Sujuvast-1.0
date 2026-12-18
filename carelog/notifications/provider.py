"""The provider neutral notification interface (SEC-V1-04, design section 11.2).

LifecycleNotification is one message of the account lifecycle, before it is
rendered. NotificationProvider is what a delivery adapter must offer: one
method, send. A provider receives the recipient address and the token only in
the call. It must deliver once or raise NotificationUnavailableError, and it
must never log, store or queue a token, a link or an address. The error has a
fixed message with no content.

The SES seam. An adapter for Amazon SES (or any other service) is a class with
a provider_id and a send method that renders the notification with
carelog.notifications.templates.render_message and hands the subject and the
text to the service. It is added to PRODUCTION_APPROVED_NOTIFICATION_PROVIDERS
only after its security review. This phase ships no such adapter, no SDK and no
AWS resource, so production stays closed (startup blocker
notification-provider-missing).

Delivery semantics. A notification is sent AFTER the commit of the change that
it reports, once, with no retry and no queue: a retry after an unknown result
could deliver one token twice, and a queue would have to store the plaintext
token. A lost or failed email is repaired by a new issue (an invitation is
issued again, a password reset is requested again), which supersedes the old
token.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from dataclasses import field
from datetime import datetime
from types import MappingProxyType
from typing import Protocol


KIND_INVITATION_NEW_ACCOUNT = "invitation-new-account"
KIND_INVITATION_EXISTING_ACCOUNT = "invitation-existing-account"
KIND_INVITATION_BOOTSTRAP = "invitation-bootstrap"
KIND_INVITATION_STANDALONE = "invitation-standalone"
KIND_PASSWORD_RESET = "password-reset"
KIND_SECURITY_PASSWORD_CHANGED = "security-password-changed"
KIND_SECURITY_MFA_CHANGED = "security-mfa-changed"
KIND_SECURITY_RECOVERY_CODE_USED = "security-recovery-code-used"

NOTIFICATION_KINDS = (
    KIND_INVITATION_NEW_ACCOUNT,
    KIND_INVITATION_EXISTING_ACCOUNT,
    KIND_INVITATION_BOOTSTRAP,
    KIND_INVITATION_STANDALONE,
    KIND_PASSWORD_RESET,
    KIND_SECURITY_PASSWORD_CHANGED,
    KIND_SECURITY_MFA_CHANGED,
    KIND_SECURITY_RECOVERY_CODE_USED,
)

# A notification of these kinds carries a token for a link.
LINK_KINDS = (
    KIND_INVITATION_NEW_ACCOUNT,
    KIND_INVITATION_EXISTING_ACCOUNT,
    KIND_INVITATION_BOOTSTRAP,
    KIND_INVITATION_STANDALONE,
    KIND_PASSWORD_RESET,
)

# A security notice carries no token and no link.
NOTICE_KINDS = (
    KIND_SECURITY_PASSWORD_CHANGED,
    KIND_SECURITY_MFA_CHANGED,
    KIND_SECURITY_RECOVERY_CODE_USED,
)

# The id prefixes of providers that are never approved in production.
NON_PRODUCTION_PROVIDER_PREFIXES = ("dev-", "test-")

# The text of an emailed token: 43 characters of the URL safe alphabet. The
# security package makes and checks the real token. This is only the shape
# check that keeps a malformed value out of a link.
TOKEN_TEXT_LENGTH = 43
TOKEN_CHARACTERS = (
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    "abcdefghijklmnopqrstuvwxyz"
    "0123456789"
    "-_"
)

MAX_RECIPIENT_LENGTH = 254
MAX_ORGANIZATION_NAME_LENGTH = 200
MAX_PUBLIC_BASE_URL_LENGTH = 256
MAX_PROVIDER_ID_LENGTH = 64

NOTIFICATION_ERROR = "invalid notification"
UNAVAILABLE_ERROR = "notification delivery is unavailable"
PROVIDER_ARGUMENT_ERROR = "invalid notification provider argument"
PROVIDER_NOT_APPROVED_ERROR = "notification provider is not approved for production"

# The providers that are approved for production and staging: provider id ->
# the exact adapter class. There is none yet, so production fails closed. A
# provider is added here only after its security review (a data processing
# agreement is a production prerequisite).
PRODUCTION_APPROVED_NOTIFICATION_PROVIDERS: Mapping[str, type] = MappingProxyType({})


class NotificationUnavailableError(Exception):
    """A notification could not be delivered.

    The message is fixed. It never holds an address, a token or a link.
    """

    def __init__(self) -> None:
        super().__init__(UNAVAILABLE_ERROR)

    def __reduce__(self) -> tuple[type, tuple]:
        return (NotificationUnavailableError, ())


@dataclass(frozen=True, slots=True)
class LifecycleNotification:
    """One message of the lifecycle, before it is rendered.

    recipient and link_token are not in the repr. link_token is None for a
    security notice. public_base_url is the validated CARELOG_PUBLIC_BASE_URL
    for a message with a link, otherwise None. organization_name and
    expires_at are None where the message has no use for them.
    """

    kind: str
    recipient: str = field(repr=False)
    link_token: str | None = field(repr=False)
    organization_name: str | None
    expires_at: datetime | None
    public_base_url: str | None = None

    def __post_init__(self) -> None:
        valid = True
        if self.kind not in NOTIFICATION_KINDS:
            valid = False
        elif not is_valid_recipient(self.recipient):
            valid = False
        elif self.kind in LINK_KINDS:
            if not is_valid_link_token(self.link_token):
                valid = False
            elif not is_valid_base_url_text(self.public_base_url):
                valid = False
        else:
            if self.link_token is not None:
                valid = False
            elif self.public_base_url is not None:
                valid = False

        if valid:
            if self.organization_name is not None:
                if not _is_valid_organization_name(self.organization_name):
                    valid = False
            if self.expires_at is not None:
                if type(self.expires_at) is not datetime:
                    valid = False

        # Raise here, outside of any except block.
        if not valid:
            raise ValueError(NOTIFICATION_ERROR)


class NotificationProvider(Protocol):
    """What a delivery adapter must offer. See the module text."""

    provider_id: str

    def send(self, notification: LifecycleNotification) -> None:
        """Deliver once or raise NotificationUnavailableError."""


def is_valid_recipient(recipient: object) -> bool:
    """Tell whether a value can be the address of a notification.

    This is a safety check, not an address validation: it keeps line breaks
    and other control characters (header injection) out of the provider call.
    """
    if type(recipient) is not str:
        return False
    if len(recipient) == 0:
        return False
    if len(recipient) > MAX_RECIPIENT_LENGTH:
        return False
    if recipient.count("@") != 1:
        return False
    for character in recipient:
        if character.isspace():
            return False
        if not character.isprintable():
            return False
    local, domain = recipient.split("@")
    if len(local) == 0 or len(domain) == 0:
        return False
    return True


def is_valid_link_token(token: object) -> bool:
    """Tell whether a value has the shape of an emailed token."""
    if type(token) is not str:
        return False
    if len(token) != TOKEN_TEXT_LENGTH:
        return False
    for character in token:
        if character not in TOKEN_CHARACTERS:
            return False
    return True


def is_notification_provider(value: object) -> bool:
    """Tell whether a value looks like a provider (an id and a send method).

    This is the shape check of the runtime wiring. The approval for
    production is require_production_notification_provider.
    """
    provider_id = getattr(value, "provider_id", None)
    if type(provider_id) is not str:
        return False
    if len(provider_id) == 0:
        return False
    if len(provider_id) > MAX_PROVIDER_ID_LENGTH:
        return False
    if not callable(getattr(value, "send", None)):
        return False
    return True


def require_production_notification_provider(
    provider: object,
    *,
    approved_providers: Mapping[str, type] | None = None,
) -> None:
    """Raise NotificationUnavailableError unless production may use the provider.

    approved_providers maps each approved provider id to the exact adapter
    class. It comes from trusted code and defaults to the allowlist of this
    module, which is empty: every provider is refused. A development or test
    id is refused first, so a configuration mistake cannot approve it. The
    exact class must match: a subclass or a look-alike is refused.
    """
    if approved_providers is None:
        approved_providers = PRODUCTION_APPROVED_NOTIFICATION_PROVIDERS
    if not isinstance(approved_providers, Mapping):
        raise TypeError(PROVIDER_ARGUMENT_ERROR)

    approved = is_notification_provider(provider)
    if approved:
        provider_id = provider.provider_id
        if provider_id.startswith(NON_PRODUCTION_PROVIDER_PREFIXES):
            approved = False
        elif provider_id not in approved_providers:
            approved = False
        elif type(provider) is not approved_providers[provider_id]:
            approved = False

    # Raise here, outside of any condition above, with a fixed message.
    if not approved:
        raise NotificationUnavailableError()


def is_valid_base_url_text(value: object) -> bool:
    # The strict check (allowed origins, https in production) is made once
    # when the notifier is built from the configuration. This is the shape
    # check that keeps a value that is no origin out of a link.
    if type(value) is not str:
        return False
    if len(value) == 0:
        return False
    if len(value) > MAX_PUBLIC_BASE_URL_LENGTH:
        return False
    if not (value.startswith("https://") or value.startswith("http://")):
        return False
    for character in value:
        if character.isspace():
            return False
        if not character.isprintable():
            return False
        if character in "?#\\":
            return False
    if value.endswith("/"):
        return False
    return True


def _is_valid_organization_name(value: object) -> bool:
    if type(value) is not str:
        return False
    if len(value) == 0:
        return False
    if len(value) > MAX_ORGANIZATION_NAME_LENGTH:
        return False
    return True
