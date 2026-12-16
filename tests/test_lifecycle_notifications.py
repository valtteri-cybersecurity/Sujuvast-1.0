"""Contract tests of the notifications of the account lifecycle (SEC-V1-04, P3).

No database and no network. These tests pin the message templates (Finnish
text, the token only in the URL fragment), the validation of a notification,
the in-memory and the development providers, the production approval of a
provider, the delivery after a commit (a failure never raises and never logs a
secret), the validation of CARELOG_PUBLIC_BASE_URL, and two static rules: no
module builds a link from a request, and the operator cannot touch a factor.
Every address, token and name is synthetic.
"""

import ast
import logging
from datetime import datetime
from datetime import timezone
from pathlib import Path
from types import MappingProxyType

import pytest

from carelog.config.errors import ConfigurationError
from carelog.config.public_base_url import parse_public_base_url
from carelog.config.public_base_url import read_public_base_url
from carelog.notifications import provider as provider_module
from carelog.notifications import synthetic
from carelog.notifications.delivery import LifecycleNotifier
from carelog.notifications.delivery import build_lifecycle_notifier
from carelog.notifications.provider import KIND_INVITATION_BOOTSTRAP
from carelog.notifications.provider import KIND_INVITATION_EXISTING_ACCOUNT
from carelog.notifications.provider import KIND_INVITATION_NEW_ACCOUNT
from carelog.notifications.provider import KIND_INVITATION_STANDALONE
from carelog.notifications.provider import KIND_PASSWORD_RESET
from carelog.notifications.provider import KIND_SECURITY_MFA_CHANGED
from carelog.notifications.provider import KIND_SECURITY_PASSWORD_CHANGED
from carelog.notifications.provider import KIND_SECURITY_RECOVERY_CODE_USED
from carelog.notifications.provider import NOTIFICATION_KINDS
from carelog.notifications.provider import LifecycleNotification
from carelog.notifications.provider import NotificationUnavailableError
from carelog.notifications.provider import require_production_notification_provider
from carelog.notifications.synthetic import DevelopmentNotificationProvider
from carelog.notifications.synthetic import SyntheticNotificationProvider
from carelog.notifications.templates import render_message
from carelog.security.tokens import generate_token

BASE_URL = "https://app.carelog.example"
RECIPIENT = "synthetic.person@example.com"
ORGANIZATION = "Synthetic Home Care"
EXPIRES_AT = datetime(2030, 1, 2, 3, 4, tzinfo=timezone.utc)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = PROJECT_ROOT / "carelog"


def make_notification(kind=KIND_INVITATION_NEW_ACCOUNT, token=None, name=ORGANIZATION):
    if kind in provider_module.LINK_KINDS:
        if token is None:
            token = generate_token()
        return LifecycleNotification(
            kind=kind,
            recipient=RECIPIENT,
            link_token=token,
            organization_name=name,
            expires_at=EXPIRES_AT,
            public_base_url=BASE_URL,
        )
    return LifecycleNotification(
        kind=kind,
        recipient=RECIPIENT,
        link_token=None,
        organization_name=None,
        expires_at=None,
    )


class ApprovedProductionProvider:
    provider_id = "prod-mail-x"

    def send(self, notification):
        return None


class SubclassOfApprovedProvider(ApprovedProductionProvider):
    pass


class FailingProvider:
    provider_id = "dev-failing"

    def send(self, notification):
        raise RuntimeError("delivery failed for " + notification.recipient)


# TEMPLATES


@pytest.mark.parametrize(
    "kind,path",
    [
        (KIND_INVITATION_NEW_ACCOUNT, "/kutsu"),
        (KIND_INVITATION_EXISTING_ACCOUNT, "/kutsu"),
        (KIND_INVITATION_BOOTSTRAP, "/kutsu"),
        (KIND_INVITATION_STANDALONE, "/kutsu"),
        (KIND_PASSWORD_RESET, "/salasana"),
    ],
)
def test_the_token_is_only_in_the_fragment_of_the_link(kind, path):
    token = generate_token()

    rendered = render_message(make_notification(kind, token=token))

    link = BASE_URL + path + "#t=" + token
    assert link in rendered.text
    # The token is never in a query and never in the subject.
    assert "?" not in rendered.text
    assert token not in rendered.subject
    assert rendered.text.count(token) == 1


def test_messages_are_in_finnish():
    invitation = render_message(make_notification(KIND_INVITATION_NEW_ACCOUNT))
    reset = render_message(make_notification(KIND_PASSWORD_RESET))

    assert invitation.subject == "Kutsu Sujuvast-palveluun: " + ORGANIZATION
    assert "Luo tunnuksesi" in invitation.text
    assert reset.subject == "Sujuvast: salasanan palautus"
    assert "Jos et pyytänyt palautusta" in reset.text


@pytest.mark.parametrize(
    "kind",
    [
        KIND_SECURITY_PASSWORD_CHANGED,
        KIND_SECURITY_MFA_CHANGED,
        KIND_SECURITY_RECOVERY_CODE_USED,
    ],
)
def test_security_notices_have_no_link_and_no_token(kind):
    rendered = render_message(make_notification(kind))

    assert "http" not in rendered.text
    assert "#t=" not in rendered.text
    assert rendered.subject.startswith("Sujuvast:")


def test_every_kind_has_a_template():
    for kind in NOTIFICATION_KINDS:
        rendered = render_message(make_notification(kind))
        assert rendered.subject != ""
        assert rendered.text != ""


def test_an_organization_name_cannot_add_a_line_to_the_subject():
    name = "Evil Org\r\nBcc: attacker@example.com"

    rendered = render_message(make_notification(KIND_INVITATION_NEW_ACCOUNT, name=name))

    assert "\n" not in rendered.subject
    assert "\r" not in rendered.subject


def test_a_rendered_message_hides_its_text_in_the_repr():
    token = generate_token()

    rendered = render_message(make_notification(KIND_PASSWORD_RESET, token=token))

    assert token not in repr(rendered)


# VALIDATION OF A NOTIFICATION


@pytest.mark.parametrize(
    "recipient",
    [
        "",
        "no-at-sign.example.com",
        "two@@example.com",
        "a@b@example.com",
        "line@example.com\nBcc: x@example.com",
        "space in@example.com",
        "@example.com",
        "local@",
        "x" * 250 + "@example.com",
        None,
        42,
    ],
)
def test_a_notification_refuses_an_unsafe_recipient(recipient):
    with pytest.raises(ValueError):
        LifecycleNotification(
            kind=KIND_SECURITY_MFA_CHANGED,
            recipient=recipient,
            link_token=None,
            organization_name=None,
            expires_at=None,
        )


@pytest.mark.parametrize(
    "token",
    [None, "", "short", "x" * 42, "x" * 44, "x" * 42 + "=", "x" * 42 + "/", 7],
)
def test_a_link_notification_refuses_a_malformed_token(token):
    with pytest.raises(ValueError):
        LifecycleNotification(
            kind=KIND_PASSWORD_RESET,
            recipient=RECIPIENT,
            link_token=token,
            organization_name=None,
            expires_at=None,
            public_base_url=BASE_URL,
        )


@pytest.mark.parametrize(
    "base_url",
    [
        None,
        "",
        "app.carelog.example",
        "ftp://app.carelog.example",
        "https://app.carelog.example/",
        "https://app.carelog.example?x=1",
        "https://app.carelog.example#t",
        "https://app.carelog.example\\evil",
        "https://app.carelog.example evil",
    ],
)
def test_a_link_notification_refuses_a_base_url_that_is_no_origin(base_url):
    with pytest.raises(ValueError):
        LifecycleNotification(
            kind=KIND_PASSWORD_RESET,
            recipient=RECIPIENT,
            link_token=generate_token(),
            organization_name=None,
            expires_at=None,
            public_base_url=base_url,
        )


def test_a_notice_refuses_a_token_and_a_base_url():
    with pytest.raises(ValueError):
        LifecycleNotification(
            kind=KIND_SECURITY_MFA_CHANGED,
            recipient=RECIPIENT,
            link_token=generate_token(),
            organization_name=None,
            expires_at=None,
        )
    with pytest.raises(ValueError):
        LifecycleNotification(
            kind=KIND_SECURITY_MFA_CHANGED,
            recipient=RECIPIENT,
            link_token=None,
            organization_name=None,
            expires_at=None,
            public_base_url=BASE_URL,
        )


def test_a_notification_refuses_an_unknown_kind():
    with pytest.raises(ValueError):
        LifecycleNotification(
            kind="newsletter",
            recipient=RECIPIENT,
            link_token=None,
            organization_name=None,
            expires_at=None,
        )


def test_a_notification_repr_hides_the_recipient_and_the_token():
    token = generate_token()

    notification = make_notification(KIND_PASSWORD_RESET, token=token)

    assert token not in repr(notification)
    assert RECIPIENT not in repr(notification)


# PROVIDERS FOR TESTS AND DEVELOPMENT


def test_synthetic_providers_do_not_share_messages():
    first = SyntheticNotificationProvider()
    second = SyntheticNotificationProvider()

    first.send(make_notification(KIND_SECURITY_MFA_CHANGED))

    assert len(first.messages) == 1
    assert len(second.messages) == 0
    assert not hasattr(synthetic, "MESSAGES")


def test_synthetic_provider_records_the_message_and_hides_it():
    token = generate_token()
    provider = SyntheticNotificationProvider()

    provider.send(make_notification(KIND_INVITATION_NEW_ACCOUNT, token=token))

    sent = provider.messages[0]
    assert sent.kind == KIND_INVITATION_NEW_ACCOUNT
    assert sent.recipient == RECIPIENT
    assert sent.link_token == token
    assert token in sent.message.text
    assert token not in repr(sent)
    assert token not in repr(provider)
    # The list that is returned is a copy.
    assert type(provider.messages) is tuple


def test_synthetic_provider_can_be_told_to_fail():
    provider = SyntheticNotificationProvider()
    provider.set_failing(True)

    with pytest.raises(NotificationUnavailableError):
        provider.send(make_notification(KIND_SECURITY_MFA_CHANGED))

    assert provider.messages == ()

    provider.set_failing(False)
    provider.send(make_notification(KIND_SECURITY_MFA_CHANGED))
    assert len(provider.messages) == 1


def test_development_provider_logs_only_the_kind(caplog):
    token = generate_token()
    provider = DevelopmentNotificationProvider()

    with caplog.at_level(logging.DEBUG):
        provider.send(make_notification(KIND_INVITATION_NEW_ACCOUNT, token=token))

    text = caplog.text
    assert KIND_INVITATION_NEW_ACCOUNT in text
    assert token not in text
    assert RECIPIENT not in text
    assert BASE_URL not in text
    assert "kutsu" not in text.lower()


def test_test_and_development_providers_have_a_non_production_id():
    for provider in (SyntheticNotificationProvider(), DevelopmentNotificationProvider()):
        assert provider.provider_id.startswith(provider_module.NON_PRODUCTION_PROVIDER_PREFIXES)


# PRODUCTION APPROVAL OF A PROVIDER


def test_shipped_allowlist_of_notification_providers_is_empty():
    assert len(provider_module.PRODUCTION_APPROVED_NOTIFICATION_PROVIDERS) == 0


@pytest.mark.parametrize(
    "provider",
    [
        SyntheticNotificationProvider(),
        DevelopmentNotificationProvider(),
        ApprovedProductionProvider(),
        None,
        object(),
    ],
)
def test_production_approves_no_provider_with_the_shipped_allowlist(provider):
    with pytest.raises(NotificationUnavailableError):
        require_production_notification_provider(provider)


def test_production_approves_the_exact_listed_class_only():
    approved = MappingProxyType({"prod-mail-x": ApprovedProductionProvider})

    require_production_notification_provider(
        ApprovedProductionProvider(), approved_providers=approved
    )
    with pytest.raises(NotificationUnavailableError):
        require_production_notification_provider(
            SubclassOfApprovedProvider(), approved_providers=approved
        )


def test_production_never_approves_a_development_id_even_when_listed():
    approved = MappingProxyType(
        {
            "dev-synthetic": SyntheticNotificationProvider,
            "dev-log": DevelopmentNotificationProvider,
        }
    )

    for provider in (SyntheticNotificationProvider(), DevelopmentNotificationProvider()):
        with pytest.raises(NotificationUnavailableError):
            require_production_notification_provider(provider, approved_providers=approved)


def test_notification_error_has_a_fixed_message():
    error = NotificationUnavailableError()

    assert str(error) == provider_module.UNAVAILABLE_ERROR
    assert RECIPIENT not in str(error)


# DELIVERY AFTER A COMMIT


def test_notifier_delivers_an_invitation_with_the_trusted_link():
    token = generate_token()
    provider = SyntheticNotificationProvider()
    notifier = LifecycleNotifier(provider, BASE_URL)

    delivered = notifier.send_invitation(
        KIND_INVITATION_NEW_ACCOUNT, RECIPIENT, token, ORGANIZATION, EXPIRES_AT
    )

    assert delivered is True
    assert BASE_URL + "/kutsu#t=" + token in provider.messages[0].message.text


def test_notifier_reports_a_failure_without_raising_and_without_a_secret(caplog):
    token = generate_token()
    notifier = LifecycleNotifier(FailingProvider(), BASE_URL)

    with caplog.at_level(logging.DEBUG):
        delivered = notifier.send_password_reset(RECIPIENT, token, EXPIRES_AT)

    assert delivered is False
    assert KIND_PASSWORD_RESET in caplog.text
    assert "RuntimeError" in caplog.text
    assert token not in caplog.text
    assert RECIPIENT not in caplog.text


def test_notifier_returns_false_for_a_bad_token_instead_of_raising():
    notifier = LifecycleNotifier(SyntheticNotificationProvider(), BASE_URL)

    delivered = notifier.send_password_reset(RECIPIENT, "not-a-token", EXPIRES_AT)

    assert delivered is False


def test_notifier_accepts_only_the_kinds_of_its_method():
    notifier = LifecycleNotifier(SyntheticNotificationProvider(), BASE_URL)

    with pytest.raises(ValueError):
        notifier.send_invitation(
            KIND_PASSWORD_RESET, RECIPIENT, generate_token(), None, EXPIRES_AT
        )
    with pytest.raises(ValueError):
        notifier.send_security_notice(KIND_INVITATION_NEW_ACCOUNT, RECIPIENT)


def test_notifier_cannot_be_changed_and_hides_itself():
    notifier = LifecycleNotifier(SyntheticNotificationProvider(), BASE_URL)

    with pytest.raises(AttributeError):
        notifier._public_base_url = "https://evil.example"
    assert BASE_URL not in repr(notifier)
    assert notifier.public_base_url == BASE_URL


class FakeCursor:
    def __init__(self, row):
        self.row = row
        self.statements = []

    def __enter__(self):
        return self

    def __exit__(self, *arguments):
        return False

    def execute(self, statement, values=None):
        self.statements.append((statement, values))

    def fetchone(self):
        return self.row


class FakeConnection:
    def __init__(self, row):
        self.cursor_object = FakeCursor(row)
        self.closed = False

    def cursor(self):
        return self.cursor_object

    def rollback(self):
        return None

    def close(self):
        self.closed = True


def connect_to(connection):
    def connect():
        return connection

    return connect


def test_security_notice_for_a_user_reads_the_address_after_the_commit():
    row = (7, RECIPIENT, "Synthetic Name", "worker", True)
    connection = FakeConnection(row)
    provider = SyntheticNotificationProvider()
    notifier = LifecycleNotifier(provider, BASE_URL)

    delivered = notifier.send_security_notice_for_user(
        KIND_SECURITY_PASSWORD_CHANGED, 7, connect_to(connection)
    )

    assert delivered is True
    assert provider.messages[0].recipient == RECIPIENT
    assert connection.closed is True
    # The statement is parameterized by the user id.
    assert connection.cursor_object.statements[0][1] == (7,)


def test_security_notice_for_a_user_without_a_readable_user_sends_nothing():
    provider = SyntheticNotificationProvider()
    notifier = LifecycleNotifier(provider, BASE_URL)

    def broken_connect():
        raise OSError("synthetic connection failure")

    unreadable = notifier.send_security_notice_for_user(
        KIND_SECURITY_MFA_CHANGED, 7, broken_connect
    )
    unknown_user = notifier.send_security_notice_for_user(
        KIND_SECURITY_MFA_CHANGED, 7, connect_to(FakeConnection(None))
    )

    assert unreadable is False
    assert unknown_user is False
    assert provider.messages == ()


def test_build_notifier_validates_the_base_url_and_approves_the_provider():
    origins = (BASE_URL,)

    notifier = build_lifecycle_notifier(
        SyntheticNotificationProvider(), BASE_URL, origins, False
    )
    assert notifier.public_base_url == BASE_URL

    with pytest.raises(ConfigurationError):
        build_lifecycle_notifier(
            SyntheticNotificationProvider(), "https://other.example", origins, False
        )
    # Production: no provider is approved today.
    with pytest.raises(NotificationUnavailableError):
        build_lifecycle_notifier(SyntheticNotificationProvider(), BASE_URL, origins, True)
    with pytest.raises(NotificationUnavailableError):
        build_lifecycle_notifier(ApprovedProductionProvider(), BASE_URL, origins, True)


def test_notifier_is_not_approved_for_production_with_a_development_provider():
    notifier = LifecycleNotifier(SyntheticNotificationProvider(), BASE_URL)

    assert notifier.is_approved_for_production() is False


# CARELOG_PUBLIC_BASE_URL


def test_public_base_url_accepts_one_allowed_origin():
    assert parse_public_base_url(BASE_URL, (BASE_URL,), True) == BASE_URL
    assert (
        parse_public_base_url("http://localhost:3000", ("http://localhost:3000",), False)
        == "http://localhost:3000"
    )


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        42,
        "app.carelog.example",
        BASE_URL + "/",
        BASE_URL + "/kutsu",
        BASE_URL + "?x=1",
        BASE_URL + "#t=1",
        "https://user@app.carelog.example",
        "HTTPS://APP.CARELOG.EXAMPLE",
        " " + BASE_URL,
        BASE_URL + ",https://other.carelog.example",
        "*",
    ],
)
def test_public_base_url_refuses_what_is_not_exactly_one_origin(value):
    with pytest.raises(ConfigurationError):
        parse_public_base_url(value, (BASE_URL,), True)


def test_public_base_url_must_be_an_allowed_origin():
    with pytest.raises(ConfigurationError):
        parse_public_base_url("https://other.carelog.example", (BASE_URL,), True)
    with pytest.raises(ConfigurationError):
        parse_public_base_url(BASE_URL, (), True)


def test_production_and_staging_accept_https_only():
    with pytest.raises(ConfigurationError):
        parse_public_base_url(
            "http://app.carelog.example", ("http://app.carelog.example",), True
        )


def test_public_base_url_error_holds_no_value():
    with pytest.raises(ConfigurationError) as exc:
        parse_public_base_url("https://secret-marker.example/x", (BASE_URL,), True)

    assert "secret-marker" not in str(exc.value) + repr(exc.value)


def test_read_public_base_url_reads_the_environment():
    environ = {
        "CARELOG_ENV": "development",
        "CARELOG_ALLOWED_ORIGINS": "http://localhost:3000",
        "CARELOG_PUBLIC_BASE_URL": "http://localhost:3000",
    }

    assert read_public_base_url(environ) == "http://localhost:3000"


def test_read_public_base_url_has_no_default():
    environ = {
        "CARELOG_ENV": "development",
        "CARELOG_ALLOWED_ORIGINS": "http://localhost:3000",
    }

    with pytest.raises(ConfigurationError):
        read_public_base_url(environ)


def test_read_public_base_url_refuses_http_in_production():
    environ = {
        "CARELOG_ENV": "production",
        "CARELOG_ALLOWED_ORIGINS": "http://app.carelog.example",
        "CARELOG_PUBLIC_BASE_URL": "http://app.carelog.example",
    }

    with pytest.raises(ConfigurationError):
        read_public_base_url(environ)


# STATIC RULES


def parse_module(relative_path):
    path = PROJECT_ROOT / relative_path
    return ast.parse(path.read_text(encoding="utf-8"), filename=relative_path)


def parse_all_modules(directory):
    trees = {}
    for path in sorted((PACKAGE_ROOT / directory).rglob("*.py")):
        relative = path.relative_to(PROJECT_ROOT).as_posix()
        trees[relative] = ast.parse(path.read_text(encoding="utf-8"), filename=relative)
    return trees


def collect_docstring_ids(tree):
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if len(node.body) > 0 and isinstance(node.body[0], ast.Expr):
                value = node.body[0].value
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    ids.add(id(value))
    return ids


# No code of the application builds a link from a request. The names below are
# the ways to take a host from a request or a framework URL object.
FORBIDDEN_LINK_ATTRIBUTES = ("base_url", "url_for", "url_path_for")
FORBIDDEN_LINK_HEADERS = (
    "host",
    "x-forwarded-host",
    "x-forwarded-proto",
    "x-forwarded-port",
    "origin",
    "referer",
)

# The modules that build or send a link. They must not read a request at all.
LINK_MODULE_DIRECTORIES = ("notifications", "services")
LINK_MODULE_FILES = (
    "carelog/config/public_base_url.py",
    "carelog/security/lifecycle_gates.py",
    "carelog/security/operator_commands.py",
    "carelog/security/operator_cli.py",
)


def test_no_module_takes_a_link_from_a_framework_url_object():
    violations = []
    for relative, tree in parse_all_modules("").items():
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute):
                if node.attr in FORBIDDEN_LINK_ATTRIBUTES:
                    violations.append((relative, node.attr))

    assert violations == []


def test_the_modules_that_make_links_read_no_request_and_no_header():
    trees = {}
    for directory in LINK_MODULE_DIRECTORIES:
        trees.update(parse_all_modules(directory))
    for relative in LINK_MODULE_FILES:
        trees[relative] = parse_module(relative)

    violations = []
    for relative, tree in trees.items():
        docstrings = collect_docstring_ids(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if id(node) in docstrings:
                    continue
                if node.value.lower() in FORBIDDEN_LINK_HEADERS:
                    violations.append((relative, node.value))
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                module = ""
                if isinstance(node, ast.ImportFrom) and node.module is not None:
                    module = node.module
                names = [module]
                for alias in node.names:
                    names.append(alias.name)
                for name in names:
                    first = name.split(".")[0]
                    if first in ("fastapi", "starlette"):
                        violations.append((relative, name))

    assert violations == []


def test_the_templates_build_every_link_from_the_base_url_and_a_fragment():
    tree = parse_module("carelog/notifications/templates.py")
    constants = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            constants.append(node.value)

    assert "#t=" in constants
    for value in constants:
        assert "?t=" not in value
        assert "?token" not in value
        assert "http://" not in value
        assert "https://" not in value
