"""Offline tests of the Aurora DSQL live smoke tool (DSQL-LIVE-01).

No network, no AWS and no database: the gates, the identity check and the
credential renewal are tested with fake AWS CLI output.
"""

import argparse
import json
import pickle
from datetime import datetime
from datetime import timedelta
from datetime import timezone

import pytest

from devtools import dsql_live_smoke
from devtools.dsql_live_smoke import RefusedError

CLUSTER_ID = "abcdefghijklmnopqrstuvwxyz"
NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)


def make_args(**changes):
    values = {
        "cluster_id": CLUSTER_ID,
        "root_cert": "/nonexistent/AmazonRootCA1.pem",
        "wrong_root_cert": None,
        "runtime_profile": "sujuvast-dev-runtime",
        "skip_token_checks": False,
        "i_have_approval": True,
    }
    for name in changes:
        values[name] = changes[name]
    return argparse.Namespace(**values)


def make_environ(**changes):
    values = {
        "CARELOG_ENV": "development",
        "CARELOG_DSQL_LIVE_APPROVED_CLUSTER": CLUSTER_ID,
    }
    for name in changes:
        values[name] = changes[name]
    return values


def exported(access_key_id="ASIAEXAMPLEEXAMPLE", expiration=None):
    if expiration is None:
        expiration = NOW + timedelta(hours=1)
    return json.dumps(
        {
            "Version": 1,
            "AccessKeyId": access_key_id,
            "SecretAccessKey": "secret-example",
            "SessionToken": "session-example",
            "Expiration": expiration.isoformat(),
        }
    )


# Gates


def test_all_gates_pass_and_give_the_endpoint():
    endpoint = dsql_live_smoke.check_gates(make_args(), make_environ())

    assert endpoint == CLUSTER_ID + ".dsql.eu-north-1.on.aws"


def test_missing_approval_flag_is_refused():
    with pytest.raises(RefusedError, match="i-have-approval"):
        dsql_live_smoke.check_gates(make_args(i_have_approval=False), make_environ())


def test_run_inside_pytest_is_refused():
    environ = make_environ(PYTEST_CURRENT_TEST="tests/x.py::test (call)")

    with pytest.raises(RefusedError, match="pytest"):
        dsql_live_smoke.check_gates(make_args(), environ)


@pytest.mark.parametrize("mode", ["test", "production", "staging", ""])
def test_other_runtime_modes_are_refused(mode):
    with pytest.raises(RefusedError, match="development"):
        dsql_live_smoke.check_gates(make_args(), make_environ(CARELOG_ENV=mode))


@pytest.mark.parametrize("approved", [None, "", "otherclusterid"])
def test_cluster_must_be_approved_in_the_environment(approved):
    environ = make_environ()
    if approved is None:
        del environ["CARELOG_DSQL_LIVE_APPROVED_CLUSTER"]
    else:
        environ["CARELOG_DSQL_LIVE_APPROVED_CLUSTER"] = approved

    with pytest.raises(RefusedError, match="must equal --cluster-id"):
        dsql_live_smoke.check_gates(make_args(), environ)


@pytest.mark.parametrize("cluster_id", ["", "ABC", "abc.def", "abc/def", "a" * 64])
def test_invalid_cluster_id_is_refused(cluster_id):
    environ = make_environ(CARELOG_DSQL_LIVE_APPROVED_CLUSTER=cluster_id)

    with pytest.raises(RefusedError, match="cluster id"):
        dsql_live_smoke.check_gates(make_args(cluster_id=cluster_id), environ)


# Runtime identity


def identity(arn):
    return json.dumps({"Account": "123456789012", "Arn": arn, "UserId": "AROAEXAMPLE:s"})


def test_runtime_role_session_is_accepted():
    arn = "arn:aws:sts::123456789012:assumed-role/sujuvast-dev-dsql-runtime/botocore-session-1"

    dsql_live_smoke.check_runtime_identity(identity(arn))


@pytest.mark.parametrize(
    "arn",
    [
        "arn:aws:sts::123456789012:assumed-role/AccountFullAccessRole/owner",
        "arn:aws:sts::123456789012:assumed-role/sujuvast-dev-dsql-migrator/s",
        "arn:aws:iam::123456789012:user/sujuvast-dev-dsql-runtime",
        "arn:aws:iam::123456789012:root",
        "arn:aws:sts::123456789012:assumed-role/sujuvast-dev-dsql-runtime-x/s",
        "not-an-arn",
    ],
)
def test_other_identities_are_refused(arn):
    with pytest.raises(RefusedError, match="runtime role"):
        dsql_live_smoke.check_runtime_identity(identity(arn))


def test_unreadable_identity_is_refused():
    with pytest.raises(RefusedError, match="runtime role"):
        dsql_live_smoke.check_runtime_identity("not json")


# Exported credentials


def test_temporary_credentials_are_parsed():
    values, expiration = dsql_live_smoke.parse_exported_credentials(exported())

    assert values["AWS_ACCESS_KEY_ID"] == "ASIAEXAMPLEEXAMPLE"
    assert values["AWS_SECRET_ACCESS_KEY"] == "secret-example"
    assert values["AWS_SESSION_TOKEN"] == "session-example"
    assert expiration == NOW + timedelta(hours=1)


def test_long_lived_access_key_is_refused():
    with pytest.raises(RefusedError, match="unusable credentials"):
        dsql_live_smoke.parse_exported_credentials(exported(access_key_id="AKIAEXAMPLE"))


@pytest.mark.parametrize(
    "output",
    [
        "not json",
        "[]",
        json.dumps({"AccessKeyId": "ASIAX"}),
        json.dumps(
            {
                "AccessKeyId": "ASIAX",
                "SecretAccessKey": "s",
                "SessionToken": "t",
                "Expiration": "2026-12-13T12:00:00",
            }
        ),
    ],
)
def test_incomplete_credentials_are_refused(output):
    with pytest.raises(RefusedError, match="unusable credentials"):
        dsql_live_smoke.parse_exported_credentials(output)


class FakeCli:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = []

    def __call__(self, arguments):
        self.calls.append(list(arguments))
        return self.outputs.pop(0)


class FakeClock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


def test_credentials_are_fetched_once_and_renewed_before_expiry():
    first = exported(access_key_id="ASIAFIRST", expiration=NOW + timedelta(hours=1))
    second = exported(access_key_id="ASIASECOND", expiration=NOW + timedelta(hours=2))
    cli = FakeCli([first, second])
    clock = FakeClock(NOW)
    credentials = dsql_live_smoke.RuntimeRoleCredentials("p", runner=cli, clock=clock)

    assert credentials.get("AWS_ACCESS_KEY_ID") == "ASIAFIRST"
    assert credentials.get("AWS_SESSION_TOKEN") == "session-example"
    clock.now = NOW + timedelta(minutes=30)
    assert credentials.get("AWS_ACCESS_KEY_ID") == "ASIAFIRST"
    assert len(cli.calls) == 1

    clock.now = NOW + timedelta(minutes=56)
    assert credentials.get("AWS_ACCESS_KEY_ID") == "ASIASECOND"
    assert len(cli.calls) == 2
    assert cli.calls[0] == [
        "configure", "export-credentials", "--profile", "p", "--format", "process",
    ]


def test_credentials_that_expire_too_soon_are_refused():
    cli = FakeCli([exported(expiration=NOW + timedelta(minutes=2))])
    credentials = dsql_live_smoke.RuntimeRoleCredentials(
        "p", runner=cli, clock=FakeClock(NOW)
    )

    with pytest.raises(RefusedError, match="unusable credentials"):
        credentials.get("AWS_ACCESS_KEY_ID")


def test_credential_holders_hide_and_refuse_copies():
    cli = FakeCli([exported()])
    credentials = dsql_live_smoke.RuntimeRoleCredentials(
        "p", runner=cli, clock=FakeClock(NOW)
    )
    credentials.get("AWS_ACCESS_KEY_ID")
    provider = dsql_live_smoke.FixedTokenProvider("token-example")

    assert "secret-example" not in repr(credentials)
    assert "token-example" not in repr(provider)
    with pytest.raises(TypeError):
        pickle.dumps(credentials)
    with pytest.raises(TypeError):
        pickle.dumps(provider)
    with pytest.raises(AttributeError):
        credentials._values = {}


def test_fixed_token_claims_a_short_lifetime():
    provider = dsql_live_smoke.FixedTokenProvider("token-example")

    credential = provider.get_credential(NOW)

    assert credential.token == "token-example"
    assert credential.expires_at == NOW + timedelta(minutes=5)


def test_failed_aws_cli_hides_its_output(monkeypatch):
    class Completed:
        returncode = 255
        stdout = "secret-output"
        stderr = "secret-error"

    def fake_run(command, **options):
        return Completed()

    monkeypatch.setattr(dsql_live_smoke.subprocess, "run", fake_run)

    with pytest.raises(RefusedError) as error:
        dsql_live_smoke.run_aws_cli(["sts", "get-caller-identity"])

    assert "secret" not in str(error.value)


def test_settings_use_the_runtime_role_with_verified_tls():
    config = dsql_live_smoke.build_settings_config("h.dsql.eu-north-1.on.aws", "/c.pem")

    assert config["CARELOG_DB_ENGINE"] == "dsql"
    assert config["CARELOG_PG_USER"] == "carelog_app"
    assert config["CARELOG_PG_AUTH_MODE"] == "iam-token"
    assert config["CARELOG_PG_SSLMODE"] == "verify-full"
    assert "CARELOG_PG_PASSWORD" not in config


def test_main_refuses_without_approval_before_any_aws_call(monkeypatch):
    def no_aws(arguments):
        raise AssertionError("the AWS CLI must not be called")

    monkeypatch.setattr(dsql_live_smoke, "run_aws_cli", no_aws)

    exit_code = dsql_live_smoke.main(
        ["--cluster-id", CLUSTER_ID, "--root-cert", "/nonexistent.pem"]
    )

    assert exit_code == dsql_live_smoke.EXIT_REFUSED


# CI mode (DSQL-AUTO-01, security layer conditions): the GitHub Actions step
# exports the runtime role's temporary credentials for its own processes;
# the tool takes exactly those, never a profile, and accepts only this run's
# role session.

RUN_ID = "1234567890"
CI_SESSION = "gh-dsql-" + RUN_ID
CI_ARN = "arn:aws:sts::123456789012:assumed-role/sujuvast-dev-dsql-runtime/" + CI_SESSION


def ci_environ(**changes):
    values = {
        "GITHUB_ACTIONS": "true",
        "GITHUB_RUN_ID": RUN_ID,
        "AWS_ACCESS_KEY_ID": "ASIAEXAMPLEEXAMPLE",
        "AWS_SECRET_ACCESS_KEY": "ci-secret-value",
        "AWS_SESSION_TOKEN": "ci-session-token-value",
        "AWS_CREDENTIAL_EXPIRATION": "2026-12-13T23:00:00+00:00",
    }
    for name in changes:
        if changes[name] is None:
            values.pop(name, None)
        else:
            values[name] = changes[name]
    return values


def ci_clock():
    return datetime(2026, 12, 13, 22, 0, tzinfo=timezone.utc)


def test_ci_mode_gives_the_session_name_of_the_run():
    assert dsql_live_smoke.check_ci_environment(ci_environ()) == CI_SESSION


@pytest.mark.parametrize(
    "changes",
    [
        {"GITHUB_ACTIONS": None},
        {"GITHUB_ACTIONS": "false"},
        {"GITHUB_RUN_ID": None},
        {"GITHUB_RUN_ID": ""},
        {"GITHUB_RUN_ID": "12a"},
        {"GITHUB_RUN_ID": "1" * 21},
        {"AWS_PROFILE": "sujuvast-dev-runtime"},
    ],
)
def test_ci_mode_is_refused_outside_its_workflow_step(changes):
    with pytest.raises(RefusedError):
        dsql_live_smoke.check_ci_environment(ci_environ(**changes))


def test_ci_identity_must_be_this_runs_session_of_the_runtime_role():
    dsql_live_smoke.check_runtime_identity(identity(CI_ARN), CI_SESSION)

    other_run = CI_ARN.replace(CI_SESSION, "gh-dsql-999")
    with pytest.raises(RefusedError):
        dsql_live_smoke.check_runtime_identity(identity(other_run), CI_SESSION)
    local_session = CI_ARN.replace(CI_SESSION, "operator")
    with pytest.raises(RefusedError):
        dsql_live_smoke.check_runtime_identity(identity(local_session), CI_SESSION)


def test_step_credentials_are_taken_once_and_hidden():
    credentials = dsql_live_smoke.StepCredentials(ci_environ(), clock=ci_clock)

    assert credentials["AWS_ACCESS_KEY_ID"] == "ASIAEXAMPLEEXAMPLE"
    assert sorted(credentials) == [
        "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN",
    ]
    assert "ci-secret-value" not in repr(credentials)
    with pytest.raises(TypeError):
        pickle.dumps(credentials)
    with pytest.raises(AttributeError):
        credentials._values = {}


@pytest.mark.parametrize(
    "changes",
    [
        {"AWS_ACCESS_KEY_ID": None},
        {"AWS_SECRET_ACCESS_KEY": ""},
        {"AWS_SESSION_TOKEN": None},
        {"AWS_ACCESS_KEY_ID": "AKIAEXAMPLEEXAMPLE"},
        {"AWS_CREDENTIAL_EXPIRATION": None},
        {"AWS_CREDENTIAL_EXPIRATION": "not a time"},
        {"AWS_CREDENTIAL_EXPIRATION": "2026-12-13T23:00:00"},
        {"AWS_CREDENTIAL_EXPIRATION": "2026-12-13T22:04:00+00:00"},
    ],
)
def test_unusable_step_credentials_are_refused(changes):
    with pytest.raises(RefusedError):
        dsql_live_smoke.StepCredentials(ci_environ(**changes), clock=ci_clock)


def test_ci_main_never_asks_for_a_profile(monkeypatch, tmp_path):
    calls = []

    def fake_aws(arguments):
        calls.append(arguments)
        return json.dumps({"Arn": CI_ARN})

    environ = make_environ()
    for name, value in ci_environ(AWS_CREDENTIAL_EXPIRATION="2999-01-01T00:00:00+00:00").items():
        environ[name] = value
    monkeypatch.setattr(dsql_live_smoke, "run_aws_cli", fake_aws)
    monkeypatch.setattr(dsql_live_smoke.os, "environ", environ)

    # The root certificate does not exist, so the settings refuse the run
    # after the identity check: no connection is made.
    result = dsql_live_smoke.main(
        ["--cluster-id", CLUSTER_ID, "--root-cert", str(tmp_path / "missing.pem"),
         "--i-have-approval", "--ci"]
    )

    assert result == dsql_live_smoke.EXIT_REFUSED
    assert calls == [["sts", "get-caller-identity"]]
