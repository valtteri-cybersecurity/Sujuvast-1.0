"""Synthetic catalog of a fully populated release, independent of AWS state."""

from dataclasses import replace

import pytest

from carelog.database import dsql_acl_validator as acl
from carelog.database import dsql_security_matrix as matrix
from carelog.database.dsql_functions import definitions
from carelog.database.repositories.lock_platform_guard_without_update import lock_platform_guard_without_update


ACCOUNT = "123456789012"
ENGINE = matrix.EnginePins(
    roles=(("admin", True, True, False, False, False, False, False),),
    memberships=(),
    schemas=(("pg_catalog", "admin", ("=U/admin",)), ("information_schema", "admin", None)),
)


def deployment():
    names = []
    mappings = []
    for capability in (*matrix.existing.RUNTIME_CAPABILITIES, "business", "schema_owner", "definer"):
        names.append((capability, "test_" + capability))
        if capability not in ("schema_owner", "definer"):
            mappings.append((capability, "arn:aws:iam::" + ACCOUNT + ":role/test/" + capability))
    return matrix.Deployment(tuple(names), ACCOUNT, tuple(mappings), "test_no_grants")


def acl_strings(grants, owner):
    entries = []
    for role, codes in grants.items():
        entries.append(role + "=" + codes + "/" + owner)
    if entries:
        return entries
    return None


class Catalog:
    def __init__(self):
        pins = matrix.build_release(deployment(), ENGINE)
        sections, functions = matrix._compile_release(pins)
        self.data = {}
        for name, query in acl.CATALOG_QUERIES.items():
            self.data[query] = list(sections[name])
        for name, rows in (("defaults", pins.defaults), ("schemas", pins.schemas)):
            self.data[acl.CATALOG_QUERIES[name]] = list(rows)
        self.data[acl.CATALOG_QUERIES["system_schema_acl"]] = list(ENGINE.schemas)
        codes = {}
        for code, privilege in acl.PRIVILEGES.items():
            codes[privilege] = code
        for section, grants in (("objects", "table_acl"), ("columns", "column_acl")):
            items = {}
            for entry in sections[grants]:
                role, privilege, grantable = entry[-3:]
                assert grantable is False
                target = items.setdefault(entry[:-3], {})
                target[role] = target.get(role, "") + codes[privilege]
            rows = []
            for entry in sections[section]:
                owner = entry[-1]
                target = items.get(entry[:-1], {})
                if section == "objects":
                    target = items.get(entry[:2], {})
                    if target:
                        target[owner] = acl.ACL_CODES[entry[2]]
                rows.append(entry + (acl_strings(target, owner),))
            self.data[acl.CATALOG_QUERIES[section]] = rows
        self.data[acl.FUNCTION_NAMESPACE_QUERY] = []
        self.data[acl.FUNCTION_ROLES_QUERY] = []
        for oid, (logical, signature, body) in enumerate(definitions(), 101):
            self.data[acl.FUNCTION_ID_QUERY, (signature,)] = [(oid,)]
            self.data[acl.FUNCTION_BODY_QUERY, (signature,)] = [(body,)]
            self.data[acl.FUNCTION_NAMESPACE_QUERY].append((oid, "carelog_definer"))
            self.data[acl.FUNCTION_ROLES_QUERY].append((oid, "o", "test_definer"))
            for role, allowed in functions[oid - 101][2]:
                if allowed:
                    self.data[acl.FUNCTION_ROLES_QUERY].append((oid, "a", role))
                self.data[acl.FUNCTION_PRIVILEGE_QUERY, (role, signature, "EXECUTE")] = [(allowed,)]
                self.data[acl.FUNCTION_PRIVILEGE_QUERY, (role, signature, "EXECUTE WITH GRANT OPTION")] = [(False,)]

    def execute(self, query, parameters=None):
        if query == acl.MEMBERSHIP_QUERY:
            self.rows = []
            for role in self.data[acl.CATALOG_QUERIES["roles"]]:
                if role[0] != parameters[0]:
                    self.rows.append((role[0], False, False))
            return
        if parameters:
            query = (query, parameters)
        self.rows = self.data[query]

    def fetchall(self):
        return self.rows


def test_complete_synthetic_release():
    catalog = Catalog()
    assert len(catalog.data[acl.CATALOG_QUERIES["objects"]]) == 55 + 47
    assert len(catalog.data[acl.FUNCTION_NAMESPACE_QUERY]) == 13
    assert matrix.validate_security_acl(catalog, deployment(), engine=ENGINE)
    with pytest.raises(acl.DsqlSecurityValidationError):
        acl.require_dsql_activation()


@pytest.mark.parametrize("section", (*acl.CATALOG_QUERIES, "namespace", "owner"))
def test_extra_catalog_evidence_fails(section):
    catalog = Catalog()
    queries = dict(acl.CATALOG_QUERIES)
    queries.update(namespace=acl.FUNCTION_NAMESPACE_QUERY, owner=acl.FUNCTION_ROLES_QUERY)
    rows = catalog.data[queries[section]]
    if rows:
        rows.append(rows[0])
    else:
        rows.append(("admin", "test_business", "admin", False))
    with pytest.raises(acl.DsqlSecurityValidationError):
        matrix.validate_security_acl(catalog, deployment(), engine=ENGINE)


@pytest.mark.parametrize("drift", ("owner", "overload", "body", "public", "grant", "column", "sequence"))
def test_function_and_relation_drift(drift):
    catalog = Catalog()
    signature = "carelog_definer.lock_organization_profile_guards(bigint)"
    if drift == "owner":
        catalog.data[acl.FUNCTION_ROLES_QUERY][0] = (101, "o", "test_business")
    if drift == "overload":
        catalog.data[acl.FUNCTION_NAMESPACE_QUERY].append((999, "carelog_definer"))
    if drift == "body":
        catalog.data[acl.FUNCTION_BODY_QUERY, (signature,)] = [("SELECT 1",)]
    if drift == "public":
        catalog.data[acl.FUNCTION_PRIVILEGE_QUERY, ("test_no_grants", signature, "EXECUTE")] = [(True,)]
    if drift == "grant":
        key = ("test_business", signature, "EXECUTE WITH GRANT OPTION")
        catalog.data[acl.FUNCTION_PRIVILEGE_QUERY, key] = [(True,)]
    if drift == "column":
        rows = catalog.data[acl.CATALOG_QUERIES["columns"]]
        rows[0] = rows[0][:-1] + (["=r/test_schema_owner"],)
    if drift == "sequence":
        for row in catalog.data[acl.CATALOG_QUERIES["objects"]]:
            if row[1] == "clients_id_seq":
                row[-1].append("test_auth=w/test_schema_owner")
    with pytest.raises(acl.DsqlSecurityValidationError):
        matrix.validate_security_acl(catalog, deployment(), engine=ENGINE)


@pytest.mark.parametrize("arn", (
    "arn:aws:iam::999999999999:role/other",
    "arn:aws:iam::123456789012:user/admin",
    "arn:aws:iam::123456789012:role/test/BUSINESS",
    "arn:aws:iam::123456789012:role/../bad",
    "arn:aws:iam::123456789012:role/" + "x" * 65,
))
def test_invalid_iam_never_contacts_target(arn):
    config = deployment()
    changed = ((config.iam_roles[0][0], arn),) + config.iam_roles[1:]
    with pytest.raises(acl.DsqlSecurityValidationError, match="pinned release"):
        matrix.validate_security_acl(None, replace(config, iam_roles=changed), engine=ENGINE)


def test_platform_guard_passes_an_empty_bind_tuple():
    class Guard:
        def execute(self, query, parameters):
            assert "FOR UPDATE" in query
            assert parameters == ()

        def fetchone(self):
            return (0,)

    assert lock_platform_guard_without_update(Guard())


def test_business_cannot_choose_generated_ids_or_creation_time():
    for table, entry in matrix.build_matrix().items():
        operations = entry["roles"].get("business", {})
        for action in ("INSERT", "UPDATE"):
            columns = operations.get(action, ())
            assert "created_at" not in columns
            if table != "clients" or action != "INSERT":
                assert "id" not in columns
    assert "id" in matrix.build_matrix()["clients"]["roles"]["business"]["INSERT"]


def test_no_direct_acceptance_without_atomic_history():
    for signature, callers in matrix.function_contract().items():
        if signature.startswith((
            "redeem_invitation(", "accept_verified_invitation(",
            "redeem_documented_invitation(", "accept_documented_invitation(",
        )):
            assert callers == ()


def test_same_iam_leaf_under_a_different_path_is_rejected():
    config = deployment()
    changed = (("auth", "arn:aws:iam::123456789012:role/other/BUSINESS"),) + config.iam_roles[1:]
    with pytest.raises(ValueError):
        matrix.build_release(replace(config, iam_roles=changed), ENGINE)


def test_sequence_owned_by_wrong_column_is_refused():
    catalog = Catalog()
    rows = catalog.data[acl.CATALOG_QUERIES["sequence_owners"]]
    rows[0] = rows[0][:3] + ("organization_id", "d")
    with pytest.raises(acl.DsqlSecurityValidationError):
        matrix.validate_security_acl(catalog, deployment(), engine=ENGINE)


def test_filtered_memberships_do_not_hide_inheritance():
    class HiddenMembership(Catalog):
        def execute(self, query, parameters=None):
            super().execute(query, parameters)
            if query == acl.MEMBERSHIP_QUERY:
                self.rows[0] = (self.rows[0][0], True, False)

    with pytest.raises(acl.DsqlSecurityValidationError):
        matrix.validate_security_acl(HiddenMembership(), deployment(), engine=ENGINE)


def test_release_file_is_bound_to_cluster_and_independent_digest(tmp_path):
    import hashlib
    import json
    from dataclasses import asdict
    from devtools import dsql_release_probe as probe

    config = deployment()
    data = {
        "cluster": "fixture",
        "region": probe.smoke.REGION,
        "source_sha256": matrix.RELEASE_SHA256,
        "ddl_sha256": "a" * 64,
        "synthetic_fixture": None,
        "version": matrix.RELEASE_VERSION,
        "engine": asdict(ENGINE),
        "deployment": {
            "account": config.account_id, "roles": dict(config.role_names),
            "iam": dict(config.iam_roles), "probe": config.public_probe_role,
        },
    }
    path = tmp_path / "synthetic.json"
    raw = json.dumps(data).encode()
    path.write_bytes(raw)
    digest = hashlib.sha256(raw).hexdigest()
    loaded, engine = probe.read_contract(path, digest, "fixture", "a" * 64)
    assert loaded == config
    assert matrix.validate_security_acl(Catalog(), loaded, engine=engine)
    with pytest.raises(ValueError):
        probe.read_contract(path, digest, "other", "a" * 64)
    with pytest.raises(ValueError):
        probe.read_contract(path, digest, "fixture", "b" * 64)
    with pytest.raises(ValueError):
        probe.read_contract(path, digest, "fixture", "a" * 64, "f" * 32)
    path.write_bytes(raw + b" ")
    with pytest.raises(ValueError):
        probe.read_contract(path, digest, "fixture", "a" * 64)
    with pytest.raises(ValueError):
        probe.unique_keys([("account", ACCOUNT), ("account", ACCOUNT)])


@pytest.mark.parametrize("reply", ("committed", "conflict", "lost"))
def test_live_probe_requires_a_certain_commit_conflict(reply):
    import psycopg
    from devtools import dsql_release_probe as probe

    class Session:
        rolled_back = False

        def commit(self):
            if reply == "lost":
                raise psycopg.OperationalError()
            if reply == "conflict":
                raise psycopg.errors.SerializationFailure()

        def rollback(self):
            self.rolled_back = True

    session = Session()
    if reply == "committed":
        with pytest.raises(ValueError):
            probe.expect_conflict(session)
    elif reply == "lost":
        with pytest.raises(psycopg.OperationalError):
            probe.expect_conflict(session)
    else:
        probe.expect_conflict(session)
    assert session.rolled_back is (reply == "conflict")


def test_unreviewed_source_change_cannot_recompute_its_own_approval(monkeypatch):
    assert matrix.release_digest() == matrix.RELEASE_SHA256
    monkeypatch.setitem(matrix.existing.APP_COLUMN_PRIVILEGES["users"], "SELECT", ("id",))
    with pytest.raises(ValueError):
        matrix.build_release(deployment(), ENGINE)


@pytest.mark.parametrize("drift", ("none", "foreign", "check", "default", "generated", "invalid", "missing", "identity", "index", "sequence", "duplicate"))
def test_independent_ddl_fingerprint(drift):
    import hashlib
    import json
    from devtools import dsql_release_probe as probe

    tables = set(matrix.table_inventory())
    tables.add(matrix.JOURNAL_TABLE)
    constraints = []
    for table in sorted(tables):
        constraints.append((table, table + "_pkey", "p", True, False, False, "PRIMARY KEY (id)"))
    constraints.append(("clients", "fk", "f", True, False, False, "FOREIGN KEY (organization_id)"))
    constraints.append(("clients", "chk", "c", True, False, False, "CHECK (id > 0)"))
    defaults = [("users", "is_active", "", "false"), ("users", "email_key", "s", "lower(email)")]
    indexes = []
    identities = []
    sequences = []
    for table in sorted(tables):
        indexes.append((table, table + "_pkey", True, True, True, True, "PRIMARY KEY"))
    for name in sorted(matrix.identity_sequences()):
        identities.append((name.removesuffix("_id_seq"), "id", "d"))
        sequences.append((name, 1, 1, 9223372036854775807, 1, 1, False, "bigint"))
    evidence = [sorted(constraints), sorted(defaults), indexes, sorted(identities), sequences]
    encoded = json.dumps(evidence, separators=(",", ":"))
    if drift == "index":
        indexes[0] = indexes[0][:4] + (False, True, "PRIMARY KEY")
    if drift == "sequence":
        sequences.pop()
    if drift == "identity":
        identities.pop()
    if drift == "duplicate":
        indexes.append(indexes[0])
    digest = hashlib.sha256(encoded.encode("ascii")).hexdigest()
    if drift == "foreign":
        constraints.pop(-2)
    if drift == "check":
        constraints[-1] = constraints[-1][:-1] + ("CHECK (true)",)
    if drift == "default":
        defaults[0] = ("users", "is_active", "", "true")
    if drift == "generated":
        defaults[-1] = ("users", "email_key", "s", "email")
    if drift == "invalid":
        constraints[0] = constraints[0][:3] + (False,) + constraints[0][4:]
    if drift == "missing":
        constraints.pop(0)

    class Cursor:
        def execute(self, query):
            self.rows = [("pg_catalog",)]
            if query == probe.CONSTRAINT_QUERY:
                self.rows = constraints
            elif query == probe.DEFAULT_QUERY:
                self.rows = defaults
            elif query == probe.INDEX_QUERY:
                self.rows = indexes
            elif query == probe.IDENTITY_QUERY:
                self.rows = identities
            elif query == probe.SEQUENCE_QUERY:
                self.rows = sequences

        def fetchall(self):
            return self.rows

    if drift == "none":
        probe.validate_ddl(Cursor(), digest)
    else:
        with pytest.raises(ValueError):
            probe.validate_ddl(Cursor(), digest)
