# Renewable temporary AWS credentials with a fake loader and a fake signer.
# No AWS credential, network call or database is used.

import pickle
import threading
from datetime import datetime
from datetime import timedelta
from datetime import timezone

import pytest

from carelog.config.errors import CredentialError
from carelog.database import dsql_credentials
from carelog.database.aws_credential_source import RefreshingAwsCredentialSource
from carelog.database.aws_credential_source import TemporaryAwsCredentials
from carelog.database.dsql_credentials import DsqlCredentialProvider

NOW = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)
HOST = "abcdefghijklmnopqrstuvwxyz.dsql.eu-north-1.on.aws"
CANARY = "credential-canary-0123456789"


def make_credentials(number=1, lifetime=timedelta(hours=1), start=NOW):
    return TemporaryAwsCredentials(
        access_key_id="ASIASYNTHETIC%07d" % number,
        secret_access_key=CANARY + str(number),
        session_token="synthetic-session-" + str(number),
        expires_at=start + lifetime,
    )


class FakeLoader:
    # Gives the queued answers in order; an exception is raised
    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = 0

    def __call__(self):
        self.calls += 1
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def test_credentials_are_loaded_once_and_kept_while_fresh():
    loader = FakeLoader(make_credentials())
    source = RefreshingAwsCredentialSource(loader)

    first = source.get_credentials(NOW)
    second = source.get_credentials(NOW + timedelta(minutes=30))

    assert first is second
    assert loader.calls == 1


def test_credentials_are_renewed_inside_the_refresh_margin():
    loader = FakeLoader(make_credentials(1), make_credentials(2, timedelta(hours=2)))
    source = RefreshingAwsCredentialSource(loader)
    source.get_credentials(NOW)

    renewed = source.get_credentials(NOW + timedelta(minutes=55))

    assert renewed.access_key_id.endswith("2")
    assert loader.calls == 2


@pytest.mark.parametrize("failure", [RuntimeError(CANARY), None, "text"])
def test_a_failed_renewal_keeps_the_valid_credentials_only(failure):
    loader = FakeLoader(make_credentials(1), failure, failure)
    source = RefreshingAwsCredentialSource(loader)
    source.get_credentials(NOW)

    kept = source.get_credentials(NOW + timedelta(minutes=56))
    assert kept.access_key_id.endswith("1")

    with pytest.raises(CredentialError) as raised:
        source.get_credentials(NOW + timedelta(minutes=59, seconds=30))
    assert CANARY not in str(raised.value)
    assert raised.value.__context__ is None


def test_loaded_credentials_that_already_end_are_refused():
    loader = FakeLoader(make_credentials(1, timedelta(seconds=30)))
    source = RefreshingAwsCredentialSource(loader)

    with pytest.raises(CredentialError):
        source.get_credentials(NOW)


def test_a_clock_that_went_back_loads_again():
    loader = FakeLoader(make_credentials(1), make_credentials(2))
    source = RefreshingAwsCredentialSource(loader)
    source.get_credentials(NOW)

    again = source.get_credentials(NOW - timedelta(minutes=10))

    assert again.access_key_id.endswith("2")


def test_parallel_callers_load_only_once():
    loader = FakeLoader(make_credentials())
    source = RefreshingAwsCredentialSource(loader)
    results = []
    barrier = threading.Barrier(8)

    def ask():
        barrier.wait(timeout=10)
        results.append(source.get_credentials(NOW))

    threads = []
    for _ in range(8):
        threads.append(threading.Thread(target=ask))
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert len(results) == 8
    assert loader.calls == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"access_key_id": "AKIALONGLIVEDKEY00000"},
        {"access_key_id": ""},
        {"secret_access_key": None},
        {"session_token": "x" * 8193},
        {"expires_at": datetime(2030, 1, 1, 13, 0)},
    ],
)
def test_only_temporary_credentials_with_a_utc_end_are_accepted(changes):
    values = {
        "access_key_id": "ASIASYNTHETIC0000001",
        "secret_access_key": CANARY,
        "session_token": "synthetic-session",
        "expires_at": NOW + timedelta(hours=1),
    }
    values.update(changes)

    with pytest.raises(CredentialError) as raised:
        TemporaryAwsCredentials(**values)

    assert CANARY not in str(raised.value)


def test_credentials_and_source_hide_their_values():
    credentials = make_credentials()
    source = RefreshingAwsCredentialSource(FakeLoader(credentials))
    source.get_credentials(NOW)

    for value in (credentials, source):
        assert CANARY not in repr(value)
        assert not hasattr(value, "__dict__")
        with pytest.raises(TypeError):
            pickle.dumps(value)


class FakeSigner:
    def __init__(self, access_key_id):
        self.access_key_id = access_key_id

    def generate_db_connect_auth_token(self, **arguments):
        return "token-of-" + self.access_key_id


def use_fake_signer(monkeypatch):
    def create(region, access_key_id, secret_key, session_token):
        return FakeSigner(access_key_id)

    monkeypatch.setattr(dsql_credentials, "_create_signing_client", create)


def test_the_provider_signs_with_renewed_credentials(monkeypatch):
    use_fake_signer(monkeypatch)
    loader = FakeLoader(make_credentials(1), make_credentials(2, timedelta(hours=2)))
    provider = DsqlCredentialProvider(
        hostname=HOST, source=RefreshingAwsCredentialSource(loader)
    )

    first = provider.get_credential(NOW)
    second = provider.get_credential(NOW + timedelta(minutes=56))

    assert first.token.endswith("1")
    assert second.token.endswith("2")


def test_a_token_is_not_reported_to_outlive_its_credentials(monkeypatch):
    use_fake_signer(monkeypatch)
    loader = FakeLoader(make_credentials(1, timedelta(minutes=4)), RuntimeError("down"))
    provider = DsqlCredentialProvider(
        hostname=HOST, source=RefreshingAwsCredentialSource(loader)
    )

    credential = provider.get_credential(NOW)

    assert credential.expires_at == NOW + timedelta(minutes=4)


def test_the_provider_takes_one_place_of_credentials_only():
    source = RefreshingAwsCredentialSource(FakeLoader(make_credentials()))

    with pytest.raises(CredentialError):
        DsqlCredentialProvider(hostname=HOST, environ={}, source=source)
    with pytest.raises(CredentialError):
        DsqlCredentialProvider(hostname=HOST, source=object())
