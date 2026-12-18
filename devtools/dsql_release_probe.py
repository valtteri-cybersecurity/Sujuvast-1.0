"""Approved development cluster only. No DDL, grants or production activation."""

import argparse
import hashlib
import json
import os
import uuid
from contextlib import closing
from pathlib import Path

import psycopg

from carelog.database import dsql_admin_connection as admin
from carelog.database import dsql_application_baseline as baseline
from carelog.database import dsql_baseline as runner
from carelog.database import dsql_security_matrix as matrix
from carelog.database.dsql_credentials import _read_temporary_credentials
from carelog.database.repositories import profile_grants as grants
from carelog.profiles.profile_types import ProfileType
from devtools import dsql_live_smoke as smoke
from devtools import dsql_isolation as isolation


def require(condition):
    if not condition:
        raise ValueError("DSQL probe refused")


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result)
        result[key] = value
    return result


def read_contract(path, fingerprint, cluster, ddl_digest, fixture=None):
    # The approval digest is supplied independently of the release file.
    raw = Path(path).read_bytes()
    require(hashlib.sha256(raw).hexdigest() == fingerprint)
    data = json.loads(raw, object_pairs_hook=unique_keys)
    require(set(data) == {
        "version", "region", "cluster", "deployment", "engine", "source_sha256",
        "ddl_sha256", "synthetic_fixture",
    })
    require(data["region"] == smoke.REGION)
    require(data["source_sha256"] == matrix.RELEASE_SHA256)
    require(type(ddl_digest) is str and len(ddl_digest) == 64)
    for digit in ddl_digest:
        require(digit in "0123456789abcdef")
    require(data["ddl_sha256"] == ddl_digest)
    marker = data["synthetic_fixture"]
    if marker is not None:
        require(type(marker) is str and uuid.UUID(marker).hex == marker)
    if fixture is not None:
        require(marker == fixture)
    require(data["version"] == matrix.RELEASE_VERSION and data["cluster"] == cluster)
    deployment = data["deployment"]
    require(set(deployment) == {"roles", "account", "iam", "probe"})
    config = matrix.Deployment(
        tuple(deployment["roles"].items()), deployment["account"],
        tuple(deployment["iam"].items()), deployment["probe"],
    )
    engine = data["engine"]
    require(set(engine) == {"roles", "memberships", "schemas"})
    pins = matrix.EnginePins(
        tuple(map(tuple, engine["roles"])), tuple(map(tuple, engine["memberships"])),
        tuple(map(tuple, engine["schemas"])),
    )
    matrix._compile_release(matrix.build_release(config, pins))
    return config, pins


CONSTRAINT_QUERY = """
    SELECT t.relname, c.conname, c.contype, c.convalidated,
           c.condeferrable, c.condeferred, pg_catalog.pg_get_constraintdef(c.oid, false)
    FROM pg_catalog.pg_constraint c
    JOIN pg_catalog.pg_class t ON t.oid = c.conrelid
    JOIN pg_catalog.pg_namespace n ON n.oid = t.relnamespace
    WHERE n.nspname = 'public'
"""
DEFAULT_QUERY = """
    SELECT t.relname, a.attname, a.attgenerated,
           pg_catalog.pg_get_expr(d.adbin, d.adrelid, false)
    FROM pg_catalog.pg_attrdef d
    JOIN pg_catalog.pg_class t ON t.oid = d.adrelid
    JOIN pg_catalog.pg_namespace n ON n.oid = t.relnamespace
    JOIN pg_catalog.pg_attribute a ON a.attrelid = d.adrelid AND a.attnum = d.adnum
    WHERE n.nspname = 'public'
"""


INDEX_QUERY = """
    SELECT t.relname, i.relname, x.indisprimary, x.indisunique, x.indisvalid,
           x.indisready, pg_catalog.pg_get_indexdef(i.oid)
    FROM pg_catalog.pg_index x
    JOIN pg_catalog.pg_class t ON t.oid = x.indrelid
    JOIN pg_catalog.pg_class i ON i.oid = x.indexrelid
    JOIN pg_catalog.pg_namespace n ON n.oid = t.relnamespace
    WHERE n.nspname = 'public'
"""
IDENTITY_QUERY = """
    SELECT t.relname, a.attname, a.attidentity
    FROM pg_catalog.pg_attribute a
    JOIN pg_catalog.pg_class t ON t.oid = a.attrelid
    JOIN pg_catalog.pg_namespace n ON n.oid = t.relnamespace
    WHERE n.nspname = 'public' AND t.relkind = 'r'
      AND a.attnum > 0 AND NOT a.attisdropped AND a.attidentity <> ''
"""
SEQUENCE_QUERY = """
    SELECT t.relname, s.seqstart, s.seqincrement, s.seqmax, s.seqmin,
           s.seqcache, s.seqcycle, pg_catalog.format_type(s.seqtypid, NULL)
    FROM pg_catalog.pg_sequence s
    JOIN pg_catalog.pg_class t ON t.oid = s.seqrelid
    JOIN pg_catalog.pg_namespace n ON n.oid = t.relnamespace
    WHERE n.nspname = 'public'
"""


def validate_ddl(cursor, approved_digest):
    # The reviewed, engine-rendered manifest is external to this connection.
    # Never return the observed digest as a candidate release value.
    cursor.execute("SELECT pg_catalog.set_config('search_path', 'pg_catalog', true)")
    require(cursor.fetchall() == [("pg_catalog",)])
    evidence = []
    tables = set(matrix.table_inventory())
    tables.add(runner.JOURNAL_TABLE)
    primary = set()
    indexed_primary = set()
    for query in (CONSTRAINT_QUERY, DEFAULT_QUERY, INDEX_QUERY, IDENTITY_QUERY):
        cursor.execute(query)
        rows = cursor.fetchall()
        require(bool(rows))
        keys = set()
        for row in rows:
            require(type(row) is tuple and row[0] in tables)
            require(type(row[1]) is str and row[1] and row[:2] not in keys)
            keys.add(row[:2])
            require(type(row[-1]) is str and row[-1])
            if query == CONSTRAINT_QUERY:
                require(len(row) == 7 and row[2] in ("p", "u", "c", "f"))
                require(row[3] is True and row[4] is False and row[5] is False)
                if row[2] == "p":
                    require(row[0] not in primary)
                    primary.add(row[0])
            elif query == DEFAULT_QUERY:
                require(len(row) == 4 and row[2] in ("", "s"))
            elif query == INDEX_QUERY:
                require(len(row) == 7 and row[4] is True and row[5] is True)
                require(type(row[2]) is bool and type(row[3]) is bool)
                if row[2]:
                    require(row[3] and row[0] not in indexed_primary)
                    indexed_primary.add(row[0])
            else:
                require(len(row) == 3 and row[1:] == ("id", "d"))
        if query == IDENTITY_QUERY:
            expected = set()
            for sequence in matrix.identity_sequences():
                expected.add((sequence.removesuffix("_id_seq"), "id"))
            require(keys == expected)
        evidence.append(sorted(rows))
    require(primary == tables == indexed_primary)
    cursor.execute(SEQUENCE_QUERY)
    rows = cursor.fetchall()
    names = set()
    for row in rows:
        require(type(row) is tuple and len(row) == 8 and row[0] not in names)
        require(row[1:6] == (1, 1, 9223372036854775807, 1, 1))
        require(row[6] is False and row[7] == "bigint")
        names.add(row[0])
    require(names == matrix.identity_sequences())
    evidence.append(sorted(rows))
    raw = json.dumps(evidence, separators=(",", ":")).encode("ascii")
    require(hashlib.sha256(raw).hexdigest() == approved_digest)


def check_release(cursor, deployment, engine, ddl_digest):
    roles = dict(deployment.role_names)
    cursor.execute("SELECT current_user, session_user")
    require(cursor.fetchall() == [("admin", "admin")])
    matrix.validate_security_acl(cursor, deployment, engine=engine)
    steps = baseline.build_application_baseline_steps(roles["schema_owner"])
    journal = runner.read_journal(cursor)
    runner.check_journal(steps, journal)
    require(len(journal) == len(steps))
    for step in steps:
        require(journal[step.name][1] == runner.STATE_DONE)
        if step.async_index:
            require(step.reconcile(cursor) == runner.RECONCILE_PRESENT)
    baseline.validate_implemented_columns(cursor)
    validate_ddl(cursor, ddl_digest)


def connect_capability(config, capability, profile, endpoint, certificate):
    admin.check_pinned_root_certificate(certificate)
    role = dict(config.role_names)[capability]
    arn = dict(config.iam_roles)[capability]
    credentials = smoke.RuntimeRoleCredentials(profile)
    # Freeze this one short-lived session between STS verification and signing.
    values = _read_temporary_credentials(credentials)
    caller = admin.read_caller_arn(smoke.REGION, *values)
    expected = "arn:aws:sts::" + config.account_id + ":assumed-role/" + arn.split("/")[-1] + "/"
    require(caller.startswith(expected) and caller.count("/") == 2 and not caller.endswith("/"))
    settings = smoke.build_settings_config(endpoint, certificate)
    settings[smoke.USER_SETTING] = role
    checked = smoke.build_development_settings(settings, os.environ, smoke.MODE_DEVELOPMENT)
    fixed = dict(zip((smoke.ACCESS_KEY_VARIABLE, smoke.SECRET_KEY_VARIABLE, smoke.SESSION_TOKEN_VARIABLE), values))
    provider = smoke.create_dsql_credential_provider(endpoint, environ=fixed)
    connection = smoke.SmokeRun(checked, provider, endpoint, fixed).connect()
    try:
        require(connection.autocommit is False)
        require(connection.execute("SELECT current_user, session_user").fetchall() == [(role, role)])
        connection.rollback()
        return connection
    except Exception:
        connection.close()
        raise


def expect_conflict(connection):
    try:
        connection.commit()
    except psycopg.errors.SerializationFailure:
        connection.rollback()
        return
    raise ValueError("Missing OCC conflict")


def check_guard(reader, operator, revoke_first):
    # Never accept an existing organization's ID. The disposable baseline
    # retains the synthetic grant and revocation as append-only history.
    name = "DSQL-PROBE-" + uuid.uuid4().hex
    row = reader.execute(
        "INSERT INTO public.organizations (name, industry) VALUES (%s, 'other') RETURNING id",
        (name,),
    ).fetchone()
    reader.commit()
    organization = row[0]
    with operator.cursor() as writer:
        grant = grants.grant_alias_profile(writer, organization, "DSQL-PROBE")
        require(type(grant) is int and grant > 0)
        operator.commit()
        with reader.cursor() as cursor:
            require(grants.lock_profile_guard(cursor, organization))
            policy = grants.load_profile_policy(cursor, organization)
            require(policy.allowed_profiles == {ProfileType.ALIAS})
            require(grants.revoke_alias_profile(writer, organization, "DSQL-PROBE") == grant)
            if revoke_first:
                operator.commit()
                expect_conflict(reader)
            else:
                reader.commit()
                expect_conflict(operator)
                require(grants.revoke_alias_profile(writer, organization, "DSQL-PROBE") == grant)
                operator.commit()
            require(grants.lock_profile_guard(cursor, organization))
            require(not grants.load_profile_policy(cursor, organization).allowed_profiles)
            reader.commit()


def run(args):
    endpoint = smoke.check_gates(args, os.environ)
    ddl_digest = os.environ["CARELOG_DSQL_APPROVED_DDL_SHA256"]
    config, pins = read_contract(
        args.contract, os.environ["CARELOG_DSQL_RELEASE_SHA256"], args.cluster_id,
        ddl_digest, args.synthetic_fixture,
    )
    require(config.account_id == os.environ[admin.APPROVED_ACCOUNT_VARIABLE])
    operator_role = os.environ[admin.APPROVED_ROLE_VARIABLE]
    for capability, arn in config.iam_roles:
        require(arn.split("/")[-1].casefold() != operator_role.casefold())
    connection, identity = admin.open_dsql_admin_connection(
        cluster_id=args.cluster_id, root_certificate=args.root_cert, approval=args.i_have_approval,
    )
    with closing(connection):
        require(connection.autocommit is False)
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
            check_release(cursor, config, pins, ddl_digest)
        connection.commit()
    print("ACL, journal, columns, indexes and DDL manifest PASS")
    if not args.synthetic_profile_writes:
        require(args.synthetic_fixture is None)
        print("Read-only verification. Application and Profile races NOT RUN")
        return
    require(args.business_profile and args.operator_profile and args.auth_profile)
    require(len({args.business_profile, args.operator_profile, args.auth_profile}) == 3)
    require(args.synthetic_fixture is not None)

    def connect(capability, profile):
        return connect_capability(config, capability, profile, endpoint, args.root_cert)

    def connect_auth():
        return connect("auth", args.auth_profile)

    with (
        closing(connect("business", args.business_profile)) as reader,
        closing(connect("business", args.business_profile)) as lifecycle,
        closing(connect("operator", args.operator_profile)) as operator,
        closing(connect_auth()) as auth,
    ):
        pair = isolation.check_boundaries(reader, args.synthetic_fixture)
        print("Application organization read and write boundaries PASS")
        for tenant, revoke_first in zip(pair, (True, False), strict=True):
            session = isolation.create_session(connect_auth, tenant[0])
            isolation.check_race(reader, auth, tenant, revoke_first, expect_conflict, session)
            isolation.check_race(reader, lifecycle, tenant, revoke_first, expect_conflict)
        print("Session freshness predicate and membership fence races PASS")
        for revoke_first in (True, False):
            check_guard(reader, operator, revoke_first)
    print("Profile races PASS. Synthetic history retained. No release authorization.")
    print("BLOCKED: authenticated SecurityContext integration not verified")
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--contract", required=True)
    parser.add_argument("--cluster-id", required=True)
    parser.add_argument("--root-cert", required=True)
    parser.add_argument("--i-have-approval", action="store_true")
    parser.add_argument("--synthetic-profile-writes", action="store_true")
    parser.add_argument("--synthetic-fixture")
    parser.add_argument("--auth-profile")
    parser.add_argument("--business-profile")
    parser.add_argument("--operator-profile")
    args = parser.parse_args()
    try:
        if run(args) is False:
            return 1
    except Exception:
        print("DSQL release probe refused or failed")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
