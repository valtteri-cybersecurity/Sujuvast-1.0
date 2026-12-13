#!/usr/bin/env bash
set -euo pipefail
set +x
umask 077

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

PG_DB_NAME="carelog"
DB_USER="carelog_app"
MIGRATION_USER="carelog_migrator"
RUNTIME_ROLE_PREFIX="carelog_"
PYTHON=".venv/bin/python"

fail() {
    echo "Error: $1" >&2
    exit 1
}

# The PostgreSQL server, the carelog database and the carelog_app and
# carelog_migrator accounts are created by the administrator beforehand,
# for example in a Docker container. See README.md. The optional runtime
# capability accounts (carelog_auth, carelog_auth_state, carelog_credential,
# carelog_identity, carelog_mfa, carelog_activation,
# carelog_activation_verifier, carelog_recovery, carelog_operator and the
# maintenance and rate-limit accounts) are also created by the administrator;
# this script only sets their privileges. carelog_activation_verifier must
# be created LOGIN NOINHERIT (F-R04): the check stops on an inheriting
# verifier, and this script never changes a role attribute. The other
# accounts may keep the default INHERIT. The activation and verifier
# accounts need the NOLOGIN role carelog_activation_definer (the owner of the
# definer functions of migrations v024 and v025, a role of which
# carelog_migrator is a member WITH INHERIT TRUE, SET TRUE), the schema
# carelog_definer owned by carelog_migrator, and the role settings
# log_parameter_max_length = 0 and log_parameter_max_length_on_error = 0,
# and exactly these: any other persistent setting of the account (in any
# database) stops the check (SEC-V1-04D-R3). The administrator also revokes
# the large object functions from PUBLIC in the carelog database (the
# statement LARGE_OBJECT_ADMIN_STEP of postgres_permissions.py), and the
# server must have max_prepared_transactions = 0 (SEC-V1-04D-R4); the checks
# stop otherwise. The administrator creates them; this script never creates
# a role, never resets a setting and never changes a function privilege.

check_system_postgres() {
    # This installer is for development only. Production settings come from
    # the deployment environment and migrations are run by the deployment.
    case "${CARELOG_ENV:-}" in
        development|test)
            ;;
        production|staging)
            fail "install.sh is for development and must not run in production or staging"
            ;;
        *)
            fail "CARELOG_ENV is not set to development or test. Run: export CARELOG_ENV=development"
            ;;
    esac
    if [ -n "${AWS_LAMBDA_FUNCTION_NAME:-}" ] || [ -n "${AWS_LAMBDA_RUNTIME_API:-}" ] || [ -n "${LAMBDA_TASK_ROOT:-}" ]; then
        fail "install.sh must not run on AWS Lambda"
    fi
    if [ "$EUID" -eq 0 ]; then
        fail "Run as a regular user: bash install.sh"
    fi
    if ! command -v python3 >/dev/null 2>&1; then
        fail "python3 is required"
    fi
    if [ ! -f requirements.txt ] || [ ! -f carelog/database/postgres_migrate.py ]; then
        fail "Required CareLog files are missing"
    fi
    if [ -L .env ] || [ -L .venv ]; then
        fail ".env and .venv must not be symbolic links"
    fi
    if [ ! -f .env ]; then
        fail ".env with the CARELOG_PG_* settings is required"
    fi
    if [ ! -O .env ]; then
        fail ".env must be owned by the current user"
    fi
    if [ -e .venv ] && [ ! -O .venv ]; then
        fail ".venv must be owned by the current user"
    fi
    if command -v git >/dev/null 2>&1; then
        if git ls-files --error-unmatch .env >/dev/null 2>&1; then
            fail ".env is tracked by Git; remove it from version control first"
        fi
    fi
}

prepare_postgres_config() {
    chmod 600 .env
    "$PYTHON" - "$PG_DB_NAME" "$DB_USER" <<'PYTHON'
import os
import sys

from carelog.database.database_settings import contains_role_secrets
from carelog.database.postgres_connection import load_postgres_config

database, user = sys.argv[1:]
config = load_postgres_config()
# The runtime settings must never hold migration or maintenance secrets. The
# migration password is only asked interactively below.
if contains_role_secrets(config, production=False):
    raise SystemExit(".env must not contain migration or maintenance secrets")
if contains_role_secrets(os.environ, production=False):
    raise SystemExit("The environment must not contain migration or maintenance secrets")
if config["CARELOG_PG_HOST"] not in ("127.0.0.1", "localhost"):
    raise SystemExit("Invalid CARELOG_PG_HOST in .env")
if config["CARELOG_PG_DATABASE"] != database or config["CARELOG_PG_USER"] != user:
    raise SystemExit("Invalid PostgreSQL database or application user in .env")
PYTHON
}

validate_postgres_app_connection() {
    "$PYTHON" - "$DB_USER" "$PG_DB_NAME" <<'PYTHON'
import sys

from carelog.database.postgres_connection import get_postgres_connection

user, database = sys.argv[1:]
with get_postgres_connection() as connection, connection.cursor() as cursor:
    cursor.execute("SELECT current_user, current_database()")
    if cursor.fetchone() != (user, database):
        raise SystemExit("Connection does not use the expected application account")
PYTHON
}

run_postgres_migrations() {
    local migration_password
    # The migration password is asked every time and never saved to a file.
    read -r -s -p "Password for $MIGRATION_USER: " migration_password
    echo
    if [ -z "$migration_password" ]; then
        fail "The password for $MIGRATION_USER is required"
    fi

    # The migration account owns the tables. After the migrations it
    # resets the privileges of carelog_app and checks that nothing extra
    # remains. Then it resets and checks the privileges of every runtime
    # capability account (carelog_<capability>, for example carelog_auth)
    # that the administrator has created. A missing account is skipped:
    # nothing is created here. Resetting removes privileges that a newer
    # migration took away from a capability. The definer role (owner of the
    # definer functions) is set up before the capability accounts, because
    # EXECUTE is granted only on functions that it owns. A capability
    # account that executes definer functions stops the script if the
    # definer role is missing.
    echo "Running PostgreSQL migrations with the migration account..."
    printf '%s\n' "$migration_password" | "$PYTHON" -c '
import sys

from carelog.database.postgres_connection import get_postgres_connection
from carelog.database.postgres_migrate import run_postgres_migrations
from carelog.database.postgres_permissions import DEFINER_ROLE
from carelog.database.postgres_permissions import MIGRATION_USER
from carelog.database.postgres_permissions import RUNTIME_CAPABILITIES
from carelog.database.postgres_permissions import RUNTIME_FUNCTIONS
from carelog.database.postgres_permissions import apply_app_permissions
from carelog.database.postgres_permissions import apply_definer_permissions
from carelog.database.postgres_permissions import apply_runtime_permissions

app_user = sys.argv[1]
role_prefix = sys.argv[2]
password = sys.stdin.readline().rstrip("\n")
run_postgres_migrations(password=password)
apply_app_permissions(app_user, password=password)

capabilities = sorted(RUNTIME_CAPABILITIES)
existing_roles = []
definer_exists = False
connection = get_postgres_connection(user=MIGRATION_USER, password=password)
try:
    cursor = connection.cursor()
    cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (DEFINER_ROLE,))
    if cursor.fetchone() is not None:
        definer_exists = True
    for capability in capabilities:
        role_user = role_prefix + capability
        cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role_user,))
        if cursor.fetchone() is not None:
            existing_roles.append((capability, role_user))
        else:
            print("Skipped runtime account " + role_user + ": it does not exist")
    cursor.close()
finally:
    connection.close()

executors = []
for capability, role_user in existing_roles:
    if role_user == app_user or role_user == MIGRATION_USER:
        raise SystemExit("A runtime account cannot be the application or migration account")
    if capability in RUNTIME_FUNCTIONS:
        if not definer_exists:
            raise SystemExit(
                "Runtime account " + role_user + " needs the role " + DEFINER_ROLE
                + ". An administrator must create it first"
            )
        executors.append(role_user)

if definer_exists:
    apply_definer_permissions(DEFINER_ROLE, allowed_executors=tuple(executors), password=password)
    print("Definer role " + DEFINER_ROLE + " checked")

for capability, role_user in existing_roles:
    apply_runtime_permissions(role_user, capability, password=password)
    print("Runtime account " + role_user + " checked for capability " + capability)
' "$DB_USER" "$RUNTIME_ROLE_PREFIX"
    unset migration_password
}

install_python() {
    if [ ! -f "$PYTHON" ]; then
        python3 -m venv .venv
    fi
    "$PYTHON" -m pip install -r requirements.txt
}

main() {
    check_system_postgres
    install_python
    prepare_postgres_config
    validate_postgres_app_connection
    run_postgres_migrations
    echo "CareLog installation completed successfully."
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
    trap 'exit 130' INT
    trap 'exit 143' TERM
    if [ "$#" -ne 0 ]; then
        fail "Usage: bash install.sh"
    fi
    main
fi
