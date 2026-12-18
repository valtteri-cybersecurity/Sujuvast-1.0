"""Finnish message templates of the account lifecycle (SEC-V1-04, design 11.2).

render_message turns a LifecycleNotification into a subject and a plain text
body. The texts are Finnish (user facing text). A message never holds a
password, a code, a verifier or any other secret. The only secret in a message
is the token of a link, and it is in the URL FRAGMENT:

    {CARELOG_PUBLIC_BASE_URL}/kutsu#t=<token>        invitations
    {CARELOG_PUBLIC_BASE_URL}/salasana#t=<token>     password reset

A browser never sends the fragment to a server, so the token reaches no server
log, no Referer header and no telemetry (the page reads it and sends it in the
body of a POST). The base URL is the validated one of the notification (see
carelog.config.public_base_url), never a value of a request. A GET of the link
consumes nothing.

Text that comes from a person (the organization name) is cleaned of control
characters, so it cannot add lines to a subject.
"""

from dataclasses import dataclass
from dataclasses import field
from datetime import datetime

from carelog.notifications.provider import KIND_INVITATION_BOOTSTRAP
from carelog.notifications.provider import KIND_INVITATION_EXISTING_ACCOUNT
from carelog.notifications.provider import KIND_INVITATION_NEW_ACCOUNT
from carelog.notifications.provider import KIND_INVITATION_STANDALONE
from carelog.notifications.provider import KIND_PASSWORD_RESET
from carelog.notifications.provider import KIND_SECURITY_MFA_CHANGED
from carelog.notifications.provider import KIND_SECURITY_PASSWORD_CHANGED
from carelog.notifications.provider import KIND_SECURITY_RECOVERY_CODE_USED
from carelog.notifications.provider import LifecycleNotification

INVITATION_PATH = "/kutsu"
PASSWORD_RESET_PATH = "/salasana"
FRAGMENT_PARAMETER = "#t="

DEFAULT_ORGANIZATION_TEXT = "organisaatio"

TEMPLATE_ERROR = "invalid message template argument"


@dataclass(frozen=True, slots=True)
class RenderedMessage:
    """A subject and a text body. The text can hold a link, so it is hidden."""

    subject: str
    text: str = field(repr=False)


def build_link(public_base_url: str, path: str, token: str) -> str:
    """Return the link of a message: base URL, path and the token as fragment.

    The token is NEVER put into the query. The base URL must be the validated
    one of the notification (a LifecycleNotification refuses a value that is
    not an origin).
    """
    if type(public_base_url) is not str:
        raise TypeError(TEMPLATE_ERROR)
    if type(path) is not str:
        raise TypeError(TEMPLATE_ERROR)
    if type(token) is not str:
        raise TypeError(TEMPLATE_ERROR)
    if path not in (INVITATION_PATH, PASSWORD_RESET_PATH):
        raise ValueError(TEMPLATE_ERROR)
    return public_base_url + path + FRAGMENT_PARAMETER + token


def render_message(notification: LifecycleNotification) -> RenderedMessage:
    """Render a notification as a Finnish subject and text."""
    if type(notification) is not LifecycleNotification:
        raise TypeError(TEMPLATE_ERROR)

    kind = notification.kind
    organization = _clean_text(notification.organization_name)
    if organization == "":
        organization = DEFAULT_ORGANIZATION_TEXT
    expires_at = notification.expires_at

    if kind == KIND_INVITATION_NEW_ACCOUNT:
        link = build_link(notification.public_base_url, INVITATION_PATH, notification.link_token)
        return _render_new_account(organization, link, expires_at)
    if kind == KIND_INVITATION_EXISTING_ACCOUNT:
        link = build_link(notification.public_base_url, INVITATION_PATH, notification.link_token)
        return _render_existing_account(organization, link, expires_at)
    if kind == KIND_INVITATION_BOOTSTRAP:
        link = build_link(notification.public_base_url, INVITATION_PATH, notification.link_token)
        return _render_bootstrap(link, expires_at)
    if kind == KIND_INVITATION_STANDALONE:
        link = build_link(notification.public_base_url, INVITATION_PATH, notification.link_token)
        return _render_standalone(link, expires_at)
    if kind == KIND_PASSWORD_RESET:
        link = build_link(
            notification.public_base_url, PASSWORD_RESET_PATH, notification.link_token
        )
        return _render_password_reset(link, expires_at)
    if kind == KIND_SECURITY_PASSWORD_CHANGED:
        return _render_password_changed()
    if kind == KIND_SECURITY_MFA_CHANGED:
        return _render_mfa_changed()
    if kind == KIND_SECURITY_RECOVERY_CODE_USED:
        return _render_recovery_code_used()
    raise ValueError(TEMPLATE_ERROR)


def _render_new_account(
    organization: str, link: str, expires_at: datetime | None
) -> RenderedMessage:
    subject = "Kutsu Sujuvast-palveluun: " + organization
    text = (
        "Hei,\n\n"
        "Sinut on kutsuttu organisaation " + organization + " jäseneksi "
        "Sujuvast-palveluun.\n\n"
        "Luo tunnuksesi ja ota kaksivaiheinen tunnistautuminen käyttöön "
        "tästä linkistä:\n\n"
        + link + "\n\n"
        + _validity_sentence("Kutsu", expires_at) +
        "Linkki on henkilökohtainen, älä välitä sitä eteenpäin.\n\n"
        "Jos et odottanut tätä kutsua, voit jättää viestin huomiotta.\n"
    )
    return RenderedMessage(subject, text)


def _render_existing_account(
    organization: str, link: str, expires_at: datetime | None
) -> RenderedMessage:
    subject = "Kutsu organisaatioon " + organization
    text = (
        "Hei,\n\n"
        "Sinut on kutsuttu organisaation " + organization + " jäseneksi "
        "Sujuvast-palvelussa.\n\n"
        "Kirjaudu sisään Sujuvastiin ja hyväksy kutsu tästä linkistä:\n\n"
        + link + "\n\n"
        + _validity_sentence("Kutsu", expires_at) +
        "Linkki on henkilökohtainen, älä välitä sitä eteenpäin.\n\n"
        "Jos et odottanut tätä kutsua, voit jättää viestin huomiotta.\n"
    )
    return RenderedMessage(subject, text)


def _render_bootstrap(link: str, expires_at: datetime | None) -> RenderedMessage:
    subject = "Sujuvast: alustuskutsu"
    text = (
        "Hei,\n\n"
        "Sinut on kutsuttu Sujuvast-palvelun ensimmäiseksi ylläpitäjäksi, "
        "joka voi perustaa organisaatioita.\n\n"
        "Luo tunnuksesi ja ota kaksivaiheinen tunnistautuminen käyttöön "
        "tästä linkistä:\n\n"
        + link + "\n\n"
        + _validity_sentence("Kutsu", expires_at) +
        "Linkki on henkilökohtainen, älä välitä sitä eteenpäin.\n\n"
        "Jos et odottanut tätä kutsua, ota yhteys palvelun ylläpitoon.\n"
    )
    return RenderedMessage(subject, text)


def _render_standalone(link: str, expires_at: datetime | None) -> RenderedMessage:
    subject = "Sujuvast: kutsu omaan työtilaan"
    text = (
        "Hei,\n\n"
        "Sinut on kutsuttu Sujuvast-palveluun perustamaan oma työtilasi.\n\n"
        "Luo tunnuksesi ja ota kaksivaiheinen tunnistautuminen käyttöön "
        "tästä linkistä:\n\n"
        + link + "\n\n"
        + _validity_sentence("Kutsu", expires_at) +
        "Linkki on henkilökohtainen, älä välitä sitä eteenpäin.\n\n"
        "Jos et odottanut tätä kutsua, ota yhteys palvelun ylläpitoon.\n"
    )
    return RenderedMessage(subject, text)


def _render_password_reset(link: str, expires_at: datetime | None) -> RenderedMessage:
    subject = "Sujuvast: salasanan palautus"
    text = (
        "Hei,\n\n"
        "Salasanan palautusta pyydettiin tälle sähköpostiosoitteelle.\n\n"
        "Voit asettaa uuden salasanan tästä linkistä:\n\n"
        + link + "\n\n"
        "Salasanan vaihtaminen vaatii myös todennussovelluksen koodin tai "
        "palautuskoodin.\n\n"
        + _validity_sentence("Linkki", expires_at) +
        "Sen voi käyttää vain kerran. Linkki on henkilökohtainen, älä välitä "
        "sitä eteenpäin.\n\n"
        "Jos et pyytänyt palautusta, älä tee mitään: salasanasi ei muutu.\n"
    )
    return RenderedMessage(subject, text)


def _render_password_changed() -> RenderedMessage:
    subject = "Sujuvast: salasanasi on vaihdettu"
    text = (
        "Hei,\n\n"
        "Sujuvast-tilisi salasana on vaihdettu ja kaikki istuntosi on "
        "päätetty. Kirjaudu uudelleen uudella salasanalla.\n\n"
        "Jos et tehnyt vaihtoa itse, ota heti yhteys organisaatiosi "
        "ylläpitäjään tai palvelun ylläpitoon.\n"
    )
    return RenderedMessage(subject, text)


def _render_mfa_changed() -> RenderedMessage:
    subject = "Sujuvast: todennussovelluksesi on vaihdettu"
    text = (
        "Hei,\n\n"
        "Sujuvast-tilisi todennussovellus on vaihdettu ja kaikki istuntosi on "
        "päätetty. Kirjaudu uudelleen uudella todennussovelluksella.\n\n"
        "Jos et tehnyt vaihtoa itse, ota heti yhteys organisaatiosi "
        "ylläpitäjään tai palvelun ylläpitoon.\n"
    )
    return RenderedMessage(subject, text)


def _render_recovery_code_used() -> RenderedMessage:
    subject = "Sujuvast: palautuskoodia on käytetty"
    text = (
        "Hei,\n\n"
        "Sujuvast-tilisi palautuskoodia on käytetty.\n\n"
        "Jos et käyttänyt koodia itse, ota heti yhteys organisaatiosi "
        "ylläpitäjään tai palvelun ylläpitoon.\n"
    )
    return RenderedMessage(subject, text)


def _clean_text(value: str | None) -> str:
    # A name that a person chose: every control character, line break and tab
    # becomes a space, so the text stays on one line.
    if value is None:
        return ""
    cleaned = []
    for character in value:
        if character.isprintable():
            cleaned.append(character)
        else:
            cleaned.append(" ")
    return "".join(cleaned).strip()


def _validity_sentence(subject: str, expires_at: datetime | None) -> str:
    # The moment is written in UTC, day first. It is information for the
    # reader: the database clock decides whether a token is still valid. A
    # message without a moment has no such sentence.
    if expires_at is None:
        return ""
    return subject + " on voimassa " + expires_at.strftime("%d.%m.%Y %H:%M") + " UTC asti. "
