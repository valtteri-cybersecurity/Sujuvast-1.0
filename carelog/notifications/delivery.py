"""Delivery of the lifecycle notifications after a commit (SEC-V1-04, 11.2).

LifecycleNotifier is the one place that the services and the API call to send
a message. It takes the validated public base URL and a provider, builds the
LifecycleNotification and calls the provider ONCE.

Rules:

- A message is sent only after the change that it reports was committed. The
  caller calls the notifier after run_protected_transaction (or the security
  service) returned. A failed or unknown commit sends nothing.
- A delivery failure never raises. The notifier returns False, logs a fixed
  line (the kind of the message and the class name of the error, nothing else)
  and the caller keeps its committed state and its response. The caller can
  tell the person to ask again: an invitation is issued again (resend) and a
  password reset is requested again. A new issue supersedes the old token, so
  a duplicate delivery of the old one is harmless.
- There is no retry and no queue. A retry after an unknown result could
  deliver one token twice, and a queue would have to keep the plaintext token.
- The token, the link, the address and the text are never logged.
- The link is built only from the base URL that the notifier was built with
  (build_lifecycle_notifier validates it against the configuration), never
  from a request.
"""

from collections.abc import Callable
from datetime import datetime
import logging

from carelog.config.public_base_url import parse_public_base_url
from carelog.database.repositories.select_user_account import select_user_account
from carelog.notifications.provider import KIND_INVITATION_BOOTSTRAP
from carelog.notifications.provider import KIND_INVITATION_EXISTING_ACCOUNT
from carelog.notifications.provider import KIND_INVITATION_NEW_ACCOUNT
from carelog.notifications.provider import KIND_INVITATION_STANDALONE
from carelog.notifications.provider import KIND_PASSWORD_RESET
from carelog.notifications.provider import LifecycleNotification
from carelog.notifications.provider import NOTICE_KINDS
from carelog.notifications.provider import NotificationProvider
from carelog.notifications.provider import NotificationUnavailableError
from carelog.notifications.provider import is_notification_provider
from carelog.notifications.provider import is_valid_base_url_text
from carelog.notifications.provider import require_production_notification_provider

INVITATION_KINDS = (
    KIND_INVITATION_NEW_ACCOUNT,
    KIND_INVITATION_EXISTING_ACCOUNT,
    KIND_INVITATION_BOOTSTRAP,
    KIND_INVITATION_STANDALONE,
)

NOTIFIER_ARGUMENT_ERROR = "invalid notifier argument"

LOGGER = logging.getLogger(__name__)


class LifecycleNotifier:
    """Sends the notifications of the lifecycle through one provider."""

    __slots__ = ("_provider", "_public_base_url")

    def __init__(self, provider: NotificationProvider, public_base_url: str) -> None:
        if not is_notification_provider(provider):
            raise TypeError(NOTIFIER_ARGUMENT_ERROR)
        if not is_valid_base_url_text(public_base_url):
            raise ValueError(NOTIFIER_ARGUMENT_ERROR)
        object.__setattr__(self, "_provider", provider)
        object.__setattr__(self, "_public_base_url", public_base_url)

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("a notifier cannot be changed")

    def __delattr__(self, name: str) -> None:
        raise AttributeError("a notifier cannot be changed")

    def __repr__(self) -> str:
        return "LifecycleNotifier(<hidden>)"

    @property
    def public_base_url(self) -> str:
        """The validated base URL that every link of this notifier uses."""
        return self._public_base_url

    def is_approved_for_production(self) -> bool:
        """Tell whether the provider may be used in production and staging."""
        approved = True
        try:
            require_production_notification_provider(self._provider)
        except NotificationUnavailableError:
            approved = False
        return approved

    def send_invitation(
        self,
        kind: str,
        recipient: str,
        token: str,
        organization_name: str | None,
        expires_at: datetime | None,
    ) -> bool:
        """Send an invitation. Returns True if the provider delivered it."""
        if kind not in INVITATION_KINDS:
            raise ValueError(NOTIFIER_ARGUMENT_ERROR)
        return self._deliver(
            kind, recipient, token, organization_name, expires_at, self._public_base_url
        )

    def send_password_reset(
        self, recipient: str, token: str, expires_at: datetime | None
    ) -> bool:
        """Send a password reset link. Returns True if it was delivered."""
        return self._deliver(
            KIND_PASSWORD_RESET, recipient, token, None, expires_at, self._public_base_url
        )

    def send_password_reset_for_user(
        self, user_id: int, token: str, expires_at: datetime | None, connect: Callable
    ) -> bool:
        """Send a password reset link to the address of an account.

        The address is read AFTER the reset was committed, by user id, with
        the application directory statement: the caller of the reset request
        never has the address of the account, so the stored address is the
        only recipient. A user that cannot be read gets no message. It returns
        False and never raises, like every other delivery.
        """
        recipient = _read_recipient(user_id, connect)
        if recipient is None:
            LOGGER.warning(
                "Notification not delivered: %s (no recipient)", KIND_PASSWORD_RESET
            )
            return False
        return self._deliver(
            KIND_PASSWORD_RESET, recipient, token, None, expires_at, self._public_base_url
        )

    def send_security_notice(self, kind: str, recipient: str) -> bool:
        """Send a security notice (no token, no link) to an address."""
        if kind not in NOTICE_KINDS:
            raise ValueError(NOTIFIER_ARGUMENT_ERROR)
        return self._deliver(kind, recipient, None, None, None, None)

    def send_security_notice_for_user(
        self, kind: str, user_id: int, connect: Callable
    ) -> bool:
        """Send a security notice to the address of an account.

        The address is read AFTER the commit, with the application directory
        statement by user id (the caller of the service knows the id, never
        the address). A user that cannot be read gets no message.
        """
        if kind not in NOTICE_KINDS:
            raise ValueError(NOTIFIER_ARGUMENT_ERROR)
        recipient = _read_recipient(user_id, connect)
        if recipient is None:
            LOGGER.warning("Notification not delivered: %s (no recipient)", kind)
            return False
        return self._deliver(kind, recipient, None, None, None, None)

    def _deliver(
        self,
        kind: str,
        recipient: str,
        token: str | None,
        organization_name: str | None,
        expires_at: datetime | None,
        base_url: str | None,
    ) -> bool:
        delivered = False
        try:
            notification = LifecycleNotification(
                kind=kind,
                recipient=recipient,
                link_token=token,
                organization_name=organization_name,
                expires_at=expires_at,
                public_base_url=base_url,
            )
            self._provider.send(notification)
            delivered = True
        except Exception as error:
            # The error is never allowed to change the committed state or the
            # response, and its text is not logged: it could hold an address.
            LOGGER.warning(
                "Notification not delivered: %s (%s)", kind, type(error).__name__
            )
        return delivered


def build_lifecycle_notifier(
    provider: NotificationProvider,
    public_base_url: object,
    allowed_origins: object,
    production: bool,
) -> LifecycleNotifier:
    """Build a notifier from the configuration, or raise.

    public_base_url is the text of CARELOG_PUBLIC_BASE_URL. It must be an
    allowed origin (https in production). In production the provider must also
    be approved (an empty allowlist today, so production never gets one).
    ConfigurationError and NotificationUnavailableError are raised with fixed
    messages.
    """
    base_url = parse_public_base_url(public_base_url, allowed_origins, production)
    if production:
        require_production_notification_provider(provider)
    return LifecycleNotifier(provider, base_url)


def _read_recipient(user_id: int, connect: Callable) -> str | None:
    # A short connection after the commit. Any failure means no recipient: the
    # committed change must not fail because a notice cannot be sent.
    if type(user_id) is not int:
        return None
    if user_id < 1:
        return None

    recipient = None
    connection = None
    try:
        connection = connect()
        with connection.cursor() as cursor:
            account = select_user_account(cursor, user_id)
        if account is not None:
            recipient = account["email"]
        connection.rollback()
    except Exception as error:
        LOGGER.warning("Recipient not read: %s", type(error).__name__)
        recipient = None
    finally:
        if connection is not None:
            try:
                connection.close()
            except Exception as error:
                LOGGER.warning("Connection not closed: %s", type(error).__name__)
    return recipient
