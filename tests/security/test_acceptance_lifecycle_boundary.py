"""Fail-closed integration boundary for invitation document acknowledgements."""

from datetime import datetime
from datetime import timezone
from types import SimpleNamespace

import pytest

from carelog.security.acceptance_documents import PRODUCTION_DOCUMENT_REGISTRY
from carelog.security.lifecycle_api import LifecycleApi
from carelog.security.lifecycle_support import LifecycleUnavailableError


def fixed_clock():
    return datetime(2026, 12, 14, tzinfo=timezone.utc)


def test_inspection_exposes_only_backend_approved_document_metadata():
    api = LifecycleApi()
    runtime = SimpleNamespace()

    assert api.accepted_document_versions(runtime) == ()
    assert len(PRODUCTION_DOCUMENT_REGISTRY) == 0


def test_redemption_fails_closed_before_database_work_without_document_registry(
    monkeypatch,
):
    monkeypatch.setenv("CARELOG_ENV", "test")
    api = LifecycleApi()
    runtime = SimpleNamespace(clock=fixed_clock)
    calls = []

    def database_must_not_be_reached(*arguments, **keywords):
        calls.append((arguments, keywords))

    runtime.lifecycle_token_limiter = database_must_not_be_reached
    runtime.activation_connect = database_must_not_be_reached
    runtime.activation_verifier_connect = database_must_not_be_reached

    with pytest.raises(LifecycleUnavailableError):
        api.redeem_invitation(
            runtime,
            "synthetic-invitation-token",
            "Synthetic User",
            "synthetic password",
            None,
            acknowledgements=None,
        )

    assert calls == []


def test_missing_guard_results_cannot_commit_an_activation():
    from carelog.database.repositories.activation_verifier_mfa import complete_verified_activation
    from carelog.database.repositories.activation_verifier_mfa import start_activation_enrollment
    from carelog.database.repositories.auth_statement import AuthStatementError

    class Cursor:
        def execute(self, query, parameters):
            self.query = query

        def fetchone(self):
            if "start_activation_enrollment" in self.query:
                return (datetime.min,)
            assert "complete_verified_activation" in self.query
            return (-1,)

    wrapped = SimpleNamespace(provider_id="test", kek_id="test", kek_version=1, wrapped_key=b"w")
    envelope = SimpleNamespace(aad_version=1, dek_id=b"d", wrapped=wrapped, payload=b"p")
    with pytest.raises(AuthStatementError):
        start_activation_enrollment(Cursor(), b"t" * 32, 1, envelope)
    with pytest.raises(AuthStatementError):
        complete_verified_activation(Cursor(), b"t" * 32, 1, 1, 1, 1, [])


def test_all_documented_writes_require_the_platform_guard_and_match_their_pins():
    import hashlib

    from carelog.database.postgres_migrations import documented_invitation_sql as contract

    writes = set()
    for name, parameters, arguments, result_type, body in contract.NEW_FUNCTIONS + contract.REPLACEMENTS:
        assert contract.EXPECTED_FUNCTIONS[name] == (
            arguments, result_type, hashlib.sha256(body.encode()).hexdigest()
        )
        if "UPDATE public.platform_guard" in body:
            writes.add(name)
            assert "SELECT pg_catalog.clock_timestamp() AS now_tz\n        FROM public.platform_guard WHERE id = 1" in body
            assert "CROSS JOIN clock AS clk" in body
    assert writes == {
        "redeem_documented_invitation", "accept_documented_invitation",
        "start_activation_enrollment", "complete_verified_activation",
    }
