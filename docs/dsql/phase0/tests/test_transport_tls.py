"""TLS-01 decision logic with a fake open_connection (no network, no name lookup)."""

import os

import pytest

import dsql_probe_lib as lib
import probe_fixtures as fx
import suite_transport as tt
from probe_test_fakes import ENDPOINT
from probe_test_fakes import FAKE_TOKEN
from probe_test_fakes import FakeCtx
from probe_test_fakes import ScriptConn
from probe_test_fakes import make_db_error
from probe_test_fakes import ok_item

DUMMY_PASSWORD = "dummy-password-not-a-token"


class FakeOpen:
    """Replacement of lib.open_connection that records every attempt and refuses bad TLS settings."""

    def __init__(self, wrong_ca_path="", accept_plain=False, accept_wrong_ca=False, accept_wrong_host=False):
        self.attempts = []
        self.wrong_ca_path = wrong_ca_path
        self.accept_plain = accept_plain
        self.accept_wrong_ca = accept_wrong_ca
        self.accept_wrong_host = accept_wrong_host

    def open(self, endpoint, root_cert, user, token, autocommit=True, options=None, hostaddr=None, sslmode="verify-full"):
        self.attempts.append(
            {"endpoint": endpoint, "root_cert": root_cert, "user": user, "token": token, "hostaddr": hostaddr, "sslmode": sslmode}
        )
        if sslmode == "disable":
            if self.accept_plain:
                return ScriptConn([ok_item()])
            raise make_db_error("SSL/TLS required by the server", "28000")
        if self.wrong_ca_path != "" and root_cert == self.wrong_ca_path:
            if self.accept_wrong_ca:
                return ScriptConn([ok_item()])
            raise make_db_error("certificate verify failed", None)
        if endpoint == "wrong-host.invalid":
            if self.accept_wrong_host:
                return ScriptConn([ok_item()])
            raise make_db_error("server certificate does not match host name", None)
        return ScriptConn([ok_item()])


def make_tls_ctx(wrong_ca_path):
    ctx = FakeCtx()
    ctx.config.endpoint = ENDPOINT
    ctx.config.root_cert = "/good/root.pem"
    ctx.config.wrong_root_cert = wrong_ca_path
    return ctx


@pytest.fixture
def resolve_to_a_fixed_address(monkeypatch):
    def fake_resolve(host):
        return "10.0.0.7"

    monkeypatch.setattr(lib, "resolve_host", fake_resolve)


def write_ca(tmp_path, content="not a real CA but not empty"):
    path = os.path.join(str(tmp_path), "other-ca.pem")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(content)
    return path


def test_usable_ca_file_rules(tmp_path):
    assert tt.usable_ca_file("")[0] is False
    assert tt.usable_ca_file("/dev/null")[0] is False
    assert tt.usable_ca_file(os.path.join(str(tmp_path), "missing.pem"))[0] is False
    assert tt.usable_ca_file(str(tmp_path))[0] is False
    empty = write_ca(tmp_path, "")
    assert tt.usable_ca_file(empty)[0] is False
    assert "empty" in tt.usable_ca_file(empty)[1]
    link = os.path.join(str(tmp_path), "null-link.pem")
    os.symlink("/dev/null", link)
    assert tt.usable_ca_file(link)[0] is False
    good = write_ca(tmp_path)
    assert tt.usable_ca_file(good) == (True, "")


def test_try_connect_with_a_dummy_password_never_asks_for_a_token(monkeypatch):
    fake = FakeOpen()
    monkeypatch.setattr(lib, "open_connection", fake.open)
    ctx = FakeCtx()
    outcome = tt.try_connect(ctx, fx.ROLE_A, "/good/root.pem", ENDPOINT, None, "disable", True)
    assert outcome.ok is False
    assert ctx.token_requests == []
    assert fake.attempts[0]["token"] == DUMMY_PASSWORD
    assert fake.attempts[0]["sslmode"] == "disable"


def test_try_connect_with_the_real_token_uses_verify_full(monkeypatch):
    fake = FakeOpen()
    monkeypatch.setattr(lib, "open_connection", fake.open)
    ctx = FakeCtx()
    outcome = tt.try_connect(ctx, fx.ROLE_A, "/good/root.pem", ENDPOINT, None)
    assert outcome.ok is True
    assert ctx.token_requests == [fx.ROLE_A]
    assert fake.attempts[0]["token"] == FAKE_TOKEN
    assert fake.attempts[0]["sslmode"] == "verify-full"


def run_tls01(monkeypatch, tmp_path, **flags):
    wrong_ca = write_ca(tmp_path)
    fake = FakeOpen(wrong_ca_path=wrong_ca, **flags)
    monkeypatch.setattr(lib, "open_connection", fake.open)
    ctx = make_tls_ctx(wrong_ca)
    result = lib.run_probe(ctx, "TLS-01", tt.probe_tls01)
    return fake, ctx, result


def test_tls01_passes_when_every_bad_setting_is_refused(monkeypatch, tmp_path, resolve_to_a_fixed_address):
    fake, ctx, result = run_tls01(monkeypatch, tmp_path)
    assert result.outcome == "PASS", result.note
    assert result.facts["wrong_ca_tested"] is True
    assert result.facts["wrong_host_tested"] is True
    plain = []
    for attempt in fake.attempts:
        if attempt["sslmode"] == "disable":
            plain.append(attempt)
    assert len(plain) == 1
    assert plain[0]["token"] == DUMMY_PASSWORD
    # The real token went only to the verify-full attempts.
    for attempt in fake.attempts:
        if attempt["token"] == FAKE_TOKEN:
            assert attempt["sslmode"] == "verify-full"


def test_tls01_fails_when_plain_text_is_accepted(monkeypatch, tmp_path, resolve_to_a_fixed_address):
    fake, ctx, result = run_tls01(monkeypatch, tmp_path, accept_plain=True)
    assert result.outcome == "FAIL"
    assert "sslmode=disable" in result.note


def test_tls01_fails_when_the_wrong_ca_is_accepted(monkeypatch, tmp_path, resolve_to_a_fixed_address):
    fake, ctx, result = run_tls01(monkeypatch, tmp_path, accept_wrong_ca=True)
    assert result.outcome == "FAIL"
    assert "wrong CA" in result.note


def test_tls01_fails_when_the_wrong_host_name_is_accepted(monkeypatch, tmp_path, resolve_to_a_fixed_address):
    fake, ctx, result = run_tls01(monkeypatch, tmp_path, accept_wrong_host=True)
    assert result.outcome == "FAIL"
    assert "wrong host name" in result.note


def test_tls01_without_a_wrong_ca_file_is_recorded_not_passed(monkeypatch, tmp_path, resolve_to_a_fixed_address):
    fake = FakeOpen()
    monkeypatch.setattr(lib, "open_connection", fake.open)
    ctx = make_tls_ctx("")
    result = lib.run_probe(ctx, "TLS-01", tt.probe_tls01)
    assert result.outcome == "RECORDED"
    assert result.facts["wrong_ca_tested"] is False


def test_tls01_when_the_name_lookup_fails_the_host_test_is_skipped(monkeypatch, tmp_path):
    def failing_resolve(host):
        raise OSError("no such host")

    monkeypatch.setattr(lib, "resolve_host", failing_resolve)
    fake, ctx, result = run_tls01(monkeypatch, tmp_path)
    assert result.outcome == "RECORDED"
    assert result.facts["wrong_host_tested"] is False


def test_tls01_positive_failure_stops_before_any_negative_test(monkeypatch, tmp_path, resolve_to_a_fixed_address):
    def refuse_everything(*args, **kwargs):
        raise make_db_error("password authentication failed", "28P01")

    monkeypatch.setattr(lib, "open_connection", refuse_everything)
    ctx = make_tls_ctx(write_ca(tmp_path))
    result = lib.run_probe(ctx, "TLS-01", tt.probe_tls01)
    assert result.outcome == "ERROR"
    assert "positive connection failed" in result.note
