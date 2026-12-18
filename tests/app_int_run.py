"""The real frontend against the real backend (APP-INT-01B), run only on request.

    python -m pytest tests/app_int_run.py -s

This file is not collected by a normal test run (its name does not start with
test_). It needs the disposable test server of the CARELOG_TEST_PG_* settings,
Node with the installed GUI dependencies and the Playwright Chromium, and the
free ports 8000 and 4174. It builds everything with the existing test
fixtures (temporary database and accounts), the local runtime of
carelog.security.local_runtime, one synthetic user with a password and an
authenticator, and then runs "npm run test:integration". The account exists
only for the run and its secrets are given only to that process.

The startup gate of the application is recorded as passed, as in the HTTP
tests: it needs a settings file, which this run does not create.
"""

import base64
import os
import secrets
import subprocess
import threading
import time
from datetime import timedelta
from pathlib import Path

import uvicorn

from carelog.api.main import app
from carelog.api.security_runtime import SecurityRuntime
from carelog.api.session_transport import load_allowed_origins
from carelog.api.startup_gate import record_startup_check
from carelog.database.repositories.insert_account_auth_state import (
    insert_account_auth_state,
)
from carelog.database.repositories.insert_password_credential import (
    insert_password_credential,
)
from carelog.security import local_runtime
from carelog.security import mfa_enrollment
from carelog.security.passwords import hash_password
from carelog.security.session_policy import system_clock
from carelog.security.totp import compute_totp
from carelog.security.totp import get_time_step
from devtools import local_app
from tests.api.auth_http_support import APP_SERVICE_MODULES
from tests.api.auth_http_support import http_env
from tests.api.auth_http_support import remove_runtime
from tests.api.auth_http_support import set_runtime
from tests.postgres_helpers import insert_membership
from tests.postgres_helpers import insert_organization
from tests.postgres_helpers import insert_user
from tests.security.test_local_runtime import use_test_definer_role
from tests.test_auth_runtime_roles import runtime_roles
from tests.test_mfa_flow import SOURCE
from tests.test_postgres_permissions import app_database

__all__ = ["app_database", "http_env", "runtime_roles"]

GUI_DIRECTORY = Path(__file__).resolve().parent.parent / "CareLog-GUI"
FRONTEND_ORIGIN = "http://127.0.0.1:4174"
BACKEND_PORT = 8000


def enroll_authenticator(parts, user_id):
    # The same two calls as an activation. The first code is of the previous
    # time step, so the sign-in of the browser uses a newer one.
    authorization = mfa_enrollment.TrustedActivationAuthorization(
        mfa_enrollment._ACTIVATION_KEY, user_id
    )
    started = mfa_enrollment.begin_first_enrollment(
        authorization,
        parts["auth_connect"],
        parts["mfa_connect"],
        parts["key_provider"],
        parts["scope_id"],
        parts["session_policy"],
        system_clock,
    )
    assert started.reason == mfa_enrollment.REASON_STARTED
    text = started.pending.seed_text
    seed = base64.b32decode(text + "=" * (-len(text) % 8))
    outcome = mfa_enrollment.confirm_enrollment(
        authorization,
        started.pending.authenticator_id,
        compute_totp(seed, get_time_step(system_clock() - timedelta(seconds=30))),
        SOURCE,
        parts["mfa_limiter"],
        parts["auth_connect"],
        parts["state_connect"],
        parts["mfa_connect"],
        parts["key_provider"],
        parts["scope_id"],
        parts["session_policy"],
        system_clock,
    )
    assert outcome.reason == mfa_enrollment.REASON_ACTIVATED
    return text


def test_the_frontend_works_against_the_real_backend(http_env, runtime_roles, monkeypatch):
    env = http_env
    # The disposable definer role of the test server around the real check
    use_test_definer_role(monkeypatch, runtime_roles[1])
    env.cursor.connection.commit()
    connects = {
        "auth": env.auth,
        "auth_state": env.state,
        "mfa": env.mfa,
        "rate_limit": env.connect_rate_limit,
        "activation": env.connect_activation,
        "activation_verifier": env.connect_verifier,
        "recovery": env.connect_recovery,
        "credential": env.connect_credential,
        local_runtime.DIRECTORY: env.connect_app,
    }
    for module in APP_SERVICE_MODULES:
        monkeypatch.setattr(module + ".get_postgres_connection", env.connect_app)
    monkeypatch.setenv("CARELOG_ENV", "test")

    def connect_for(capability):
        return connects[capability]

    parts = local_runtime.build_local_runtime_parts(
        {local_runtime.LOCAL_RUNTIME_VARIABLE: "enabled"},
        key_provider_factory=local_app.new_dev_key_provider,
        connect_for=connect_for,
    )

    email = "app-int.synthetic@example.com"
    password = "synthetic " + secrets.token_hex(12)
    user_id = insert_user(env.cursor, email, "admin", True)
    insert_account_auth_state(env.cursor, user_id)
    insert_password_credential(env.cursor, user_id, hash_password(password), "argon2id")
    organization_id = insert_organization(env.cursor, "APP-INT synthetic organization")
    insert_membership(env.cursor, organization_id, user_id, "admin")
    totp_secret = enroll_authenticator(parts, user_id)

    environment = dict(os.environ)
    environment["CARELOG_E2E_EMAIL"] = email
    environment["CARELOG_E2E_PASSWORD"] = password
    environment["CARELOG_E2E_TOTP_SECRET"] = totp_secret
    environment["CARELOG_API_TARGET"] = "http://127.0.0.1:" + str(BACKEND_PORT)

    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=BACKEND_PORT, lifespan="off", log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    set_runtime(
        SecurityRuntime(
            allowed_origins=load_allowed_origins(
                {"CARELOG_ALLOWED_ORIGINS": FRONTEND_ORIGIN}
            ),
            **parts,
        )
    )
    record_startup_check(app, True)
    try:
        thread.start()
        deadline = time.monotonic() + 30
        while not server.started:
            assert thread.is_alive() and time.monotonic() < deadline, "the backend did not start"
            time.sleep(0.1)

        result = subprocess.run(
            ["npm", "run", "test:integration"],
            cwd=GUI_DIRECTORY,
            env=environment,
            capture_output=True,
            text=True,
            timeout=600,
        )
        print(result.stdout[-6000:])
        print(result.stderr[-3000:])
        assert result.returncode == 0
        assert " skipped" not in result.stdout, "a skipped integration test is not accepted"
        assert " passed" in result.stdout
    finally:
        server.should_exit = True
        thread.join(timeout=30)
        record_startup_check(app, False)
        remove_runtime()
