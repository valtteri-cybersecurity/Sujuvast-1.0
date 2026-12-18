"""Operator-side DSQL permission candidate; emits no GRANT or IAM changes.

Unlisted rights are forbidden. This reuses the owning Security contracts,
and removes trigger-dependent business UPDATE rights pending definer parity.
It is a candidate for live probes, not authority to activate production.
"""

import json
from copy import deepcopy
from hashlib import sha256
from dataclasses import dataclass

from carelog.database.dsql_functions import function_pins

from carelog.database import dsql_application_baseline as baseline
from carelog.database import dsql_business_baseline as business
from carelog.database import dsql_security_baseline as security
from carelog.database import dsql_profile_alias_candidate as profile
from carelog.database import postgres_permissions as existing
from carelog.database.dsql_profile_alias_validation import profile_column_contract
from carelog.database.dsql_acl_validator import DsqlSecurityValidationError
from carelog.database.dsql_acl_validator import is_role_name
from carelog.database.dsql_acl_validator import parse_acl
from carelog.database.dsql_acl_validator import validate_catalog
from carelog.database.dsql_baseline import JOURNAL_TABLE


BLOCKERS = (
    "live-catalog-and-acl-proof",
    "definer-body-owner-and-bigint-parity",
    "business-note-history-definer",
    "profile-guard-occ-revocation",
    "audit-token-logging-and-c15",
)


def table_inventory():
    tables = {}
    for name, columns, statement in business.TABLES:
        tables[name] = columns
    tables["clients"] = baseline.client_definition()[0]
    tables["users"] = baseline.user_definition()[0]
    for name in security.TABLE_SQL:
        tables[name] = security.table_columns(name)
    tables.update(profile.PROFILE_GRANT_TABLE_COLUMNS)
    tables["account_document_events"] = baseline.ACCEPTANCE_COLUMNS
    tables["schema_migrations"] = baseline.HISTORY_COLUMNS
    return tables


def build_matrix():
    """Return all 54 tables with per-capability, per-operation column grants.

    Empty column tuple denotes a table operation such as DELETE. The owner
    is the unmapped schema-owner role. History/journal never get runtime ACLs.
    Reasons are the source contracts named here, not inferred permissions.
    """
    inventory = table_inventory()
    capabilities = deepcopy(existing.RUNTIME_CAPABILITIES)
    capabilities["business"] = deepcopy(existing.APP_COLUMN_PRIVILEGES)
    capabilities["definer"] = deepcopy(existing.DEFINER_PRIVILEGES)
    for table, operations in existing.APP_TABLE_PRIVILEGES.items():
        target = capabilities["business"].setdefault(table, {})
        for operation in operations:
            if operation == "UPDATE" and table == "visit_notes":
                continue
            columns = []
            if operation in ("SELECT", "INSERT", "UPDATE", "REFERENCES"):
                for column, kind, required in inventory[table]:
                    if operation == "INSERT":
                        if column in ("created_at", "updated_at"):
                            continue
                        if column == "id" and table != "clients":
                            continue
                    if operation == "UPDATE" and column in ("id", "created_at", "created_by_user_id", "organization_id"):
                        continue
                    if operation == "UPDATE" and table == "clients" and column == "profile_type":
                        continue
                    if operation in ("INSERT", "UPDATE") and column.endswith("_hex"):
                        continue
                    columns.append(column)
            target[operation] = tuple(columns)
    runtime, operator = profile_column_contract()
    capabilities["business"].update(runtime)
    capabilities["operator"]["organizations"] = {"SELECT": ("id",)}
    for table, operations in operator.items():
        capabilities["operator"][table] = operations
    capabilities["definer"]["organization_profile_guards"] = {
        "SELECT": ("organization_id", "fence_version"), "UPDATE": ("fence_version",),
    }
    # Generated keys expose the same digest, only to existing readers.
    for tables in capabilities.values():
        for table, digest in security.DIGEST_COLUMNS.items():
            if table in tables and digest in tables[table].get("SELECT", ()):
                tables[table]["SELECT"] += (digest + "_hex",)
        if "users" in tables and "email" in tables["users"].get("SELECT", ()):
            tables["users"]["SELECT"] += ("email_key",)
    result = {}
    for table, columns in inventory.items():
        roles = {}
        for capability, tables in capabilities.items():
            if table in tables:
                roles[capability] = tables[table]
        result[table] = {
            "owner": "schema_owner", "roles": roles,
            "reason": "Security capability contract; DSQL column parity; Profile operator contract",
            "deny": "All rights absent from roles, all grant options, PUBLIC and role inheritance",
        }
    return result


def function_contract():
    """The F-R04 boundary and the scoped Profile fence."""
    result = {}
    for name, signature in existing.DEFINER_FUNCTIONS:
        allowed = []
        for capability, functions in existing.RUNTIME_FUNCTIONS.items():
            if (name, signature) in functions:
                allowed.append(capability)
        # The legacy writers are permanently private. The two replacements
        # also stay closed in this release pending actual DSQL execution proof.
        if name in (
            "redeem_invitation", "accept_invitation", "accept_verified_invitation",
            "complete_account_activation", "redeem_documented_invitation",
            "accept_documented_invitation",
        ):
            allowed = []
        result[name + "(" + signature + ")"] = tuple(allowed)
    result["lock_organization_profile_guards(bigint)"] = ("business",)
    return result


def sequence_contract():
    # Identity inserts do not justify arbitrary nextval or setval access.
    return {"public.clients_id_seq": {"business": ("USAGE",)}}


def expected_table_acl(role_names):
    """Compile reviewed logical capabilities to exact catalog ACL rows.

    Role names are trusted deployment configuration. They must be distinct;
    a missing capability cannot silently remove part of the contract.
    """
    matrix = build_matrix()
    required = {"business", "definer", "schema_owner"}
    required.update(existing.RUNTIME_CAPABILITIES)
    if set(role_names) != required:
        raise ValueError("Incomplete DSQL capability mapping")
    for role in role_names.values():
        if not is_role_name(role) or role.startswith(("pg_", "rds_", "aws_")) or role in ("admin", "postgres"):
            raise ValueError("Invalid DSQL capability role")
    if len(set(role_names.values())) != len(required):
        raise ValueError("DSQL capability roles must be distinct")
    table_acl = set()
    column_acl = set()
    inventory = table_inventory()
    for table, entry in matrix.items():
        available = set()
        for column, kind, required_column in inventory[table]:
            available.add(column)
        for capability, operations in entry["roles"].items():
            for operation, columns in operations.items():
                if operation in ("DELETE", "TRUNCATE", "TRIGGER"):
                    table_acl.add(("public", table, role_names[capability], operation, False))
                else:
                    for column in columns:
                        if column not in available:
                            raise ValueError("DSQL column contract mismatch")
                        column_acl.add(("public", table, column, role_names[capability], operation, False))
    for qualified, roles in sequence_contract().items():
        schema, _, name = qualified.partition(".")
        for capability, operations in roles.items():
            for operation in operations:
                table_acl.add((schema, name, role_names[capability], operation, False))
    return frozenset(table_acl), frozenset(column_acl)


def identity_sequences():
    """Read identity definitions from the DDL used by the application baseline."""
    definitions = {}
    for table, columns, statement in business.TABLES:
        definitions[table] = statement
    definitions["clients"] = baseline.client_definition()[1]
    definitions["users"] = baseline.user_definition()[1]
    definitions.update(security.TABLE_SQL)
    definitions.update(profile.PROFILE_GRANT_TABLE_SQL)
    definitions["account_document_events"] = baseline.ACCEPTANCE_SQL
    definitions["schema_migrations"] = baseline.HISTORY_SQL

    sequences = set()
    for table, statement in definitions.items():
        # Current baseline writes each identity column definition on one line
        # (or within a one-line profile definition). Reject unfamiliar forms.
        before, marker, after = statement.upper().partition(" GENERATED BY DEFAULT AS IDENTITY (CACHE 1")
        if not marker:
            if "IDENTITY" in statement.upper().split():
                raise ValueError("Unrecognized baseline identity definition")
            continue
        if before.replace("(", " ").split()[-2:] != ["ID", "BIGINT"] or " AS IDENTITY" in after:
            raise ValueError("Unrecognized baseline identity definition")
        name = table + "_id_seq"
        options = after.partition(")")[0].split()
        if options and options != ["SEQUENCE", "NAME", "PUBLIC." + name.upper()]:
            raise ValueError("Unrecognized baseline identity sequence name")
        if len(name) > 63 or name in sequences:
            raise ValueError("Ambiguous baseline identity sequence name")
        sequences.add(name)
    return frozenset(sequences)


@dataclass(frozen=True)
class ReleasePins:
    """Fully bound immutable release. Missing sections are never defaults."""

    role_names: tuple
    role_attributes: tuple
    system_roles: tuple
    system_memberships: tuple
    schemas: tuple
    system_schemas: tuple
    defaults: tuple
    iam: tuple
    functions: tuple
    role_settings: tuple
    public_probe_role: str


@dataclass(frozen=True)
class Deployment:
    """Trusted deployment inputs, separate from database security policy."""

    role_names: tuple
    account_id: str
    iam_roles: tuple
    public_probe_role: str


@dataclass(frozen=True)
class EnginePins:
    """Independently reviewed AWS system inventory, never observed at startup."""

    roles: tuple
    memberships: tuple
    schemas: tuple


def release_digest():
    """Fingerprint migration SQL and logical grants before environment binding."""
    roles = {"definer": "definer", "business": "business", "schema_owner": "schema_owner"}
    for capability in existing.RUNTIME_CAPABILITIES:
        roles[capability] = capability
    tables, columns = expected_table_acl(roles)
    steps = []
    for step in baseline.build_application_baseline_steps(roles["schema_owner"]):
        steps.append((step.name, step.digest()))
    policy = (
        RELEASE_VERSION, steps, sorted(tables), sorted(columns),
        sorted(function_contract().items()), function_pins(roles["definer"]),
    )
    return sha256(json.dumps(policy, separators=(",", ":")).encode("ascii")).hexdigest()


def build_release(deployment, engine):
    if release_digest() != RELEASE_SHA256:
        raise ValueError
    roles = dict(deployment.role_names)
    expected_table_acl(roles)
    if len(roles) != len(deployment.role_names):
        raise ValueError
    account = deployment.account_id
    if type(account) is not str or len(account) != 12 or not account.isascii() or not account.isdecimal():
        raise ValueError
    owner = roles["schema_owner"]
    definer = roles["definer"]
    attributes = []
    public_acl = [owner + "=UC/" + owner]
    function_acl = [definer + "=UC/" + definer]
    for capability, role in roles.items():
        login = capability not in ("schema_owner", "definer")
        attributes.append((role, login, False, False, False, False, False, False))
        if capability not in ("schema_owner", "activation", "activation_verifier"):
            public_acl.append(role + "=U/" + owner)
        if capability in existing.RUNTIME_FUNCTIONS or capability == "business":
            function_acl.append(role + "=U/" + definer)
    probe = deployment.public_probe_role
    if not is_role_name(probe) or probe.startswith(("pg_", "rds_", "aws_")) or probe in ("admin", "postgres"):
        raise ValueError
    attributes.append((probe, False, False, False, False, False, False, False))
    mappings = []
    for capability, arn in deployment.iam_roles:
        if type(arn) is not str or not arn.startswith("arn:aws:iam::" + account + ":role/"):
            raise ValueError
        mappings.append((roles[capability], arn))
    pins = ReleasePins(
        role_names=deployment.role_names, role_attributes=tuple(attributes),
        system_roles=engine.roles, system_memberships=engine.memberships,
        schemas=(("public", owner, tuple(public_acl)),
                 (existing.DEFINER_SCHEMA, definer, tuple(function_acl))),
        system_schemas=engine.schemas,
        defaults=((owner, "", "f", (owner + "=X/" + owner,)),
                  (definer, "", "f", (definer + "=X/" + definer,))),
        iam=tuple(mappings), functions=function_pins(definer),
        role_settings=(), public_probe_role=probe,
    )
    _iam_section(pins, roles)
    return pins


# Internal source pin only. External deployment and DDL pins are required.
RELEASE_VERSION = "DSQL-LIVE-FINAL-02"
RELEASE_SHA256 = "4d6ccdf8614165c941c541379fea5eda0ea07c1fa836f9c255327fe92feb628c"
CONTRACT_ERROR = "DSQL pinned release contract incomplete or invalid"


def _role_attributes(rows):
    result = {}
    for name, *flags in rows:
        if not is_role_name(name) or name in result or len(flags) != 7:
            raise ValueError
        for flag in flags:
            if type(flag) is not bool:
                raise ValueError
        result[name] = tuple(flags)
    return result


def _schema_sections(pins, roles, system_roles):
    schemas = set()
    inventory = set()
    for namespace, owner, raw_acl in pins.schemas:
        if namespace not in ("public", existing.DEFINER_SCHEMA) or not is_role_name(owner):
            raise ValueError
        expected_owner = roles["schema_owner"]
        if namespace == existing.DEFINER_SCHEMA:
            expected_owner = roles["definer"]
        if owner != expected_owner or namespace in inventory:
            raise ValueError
        acl = parse_acl(raw_acl, "n")
        permitted = {(owner, owner, "USAGE", False), (owner, owner, "CREATE", False)}
        if namespace == existing.DEFINER_SCHEMA:
            for capability in (*existing.RUNTIME_FUNCTIONS, "business"):
                entry = (roles[capability], owner, "USAGE", False)
                permitted.add(entry)
        else:
            for capability, name in roles.items():
                if capability not in ("schema_owner", "activation", "activation_verifier"):
                    permitted.add((name, owner, "USAGE", False))
        if acl != permitted:
            raise ValueError
        inventory.add(namespace)
        schemas.add((namespace, owner, acl))
    if inventory != {"public", existing.DEFINER_SCHEMA}:
        raise ValueError
    system_schemas = set()
    system_acl = set()
    for name, owner, raw_acl in pins.system_schemas:
        if not is_role_name(name) or owner not in system_roles or name in inventory:
            raise ValueError
        inventory.add(name)
        system_schemas.add((name, owner))
        grants = frozenset()
        if raw_acl is not None:
            grants = parse_acl(raw_acl, "n")
        for grantee, grantor, privilege, grantable in grants:
            if grantor != owner or grantable:
                raise ValueError
            if grantee not in system_roles and (grantee != "PUBLIC" or privilege != "USAGE"):
                raise ValueError
        system_acl.add((name, owner, raw_acl is None, grants))
    for name, owner, acl in schemas:
        system_schemas.add((name, owner))
    return frozenset(schemas), frozenset(system_schemas), frozenset(system_acl)


def _default_section(pins, roles, all_roles, schema_names):
    defaults = set()
    keys = set()
    owners = {roles["schema_owner"], roles["definer"]}
    required = set()
    for role in owners:
        required.add((role, "", "f"))
    for role, schema, kind, raw_acl in pins.defaults:
        key = (role, schema, kind)
        if key in keys or role not in all_roles or (schema and schema not in schema_names):
            raise ValueError
        keys.add(key)
        acl = parse_acl(raw_acl, kind)
        for grantee, grantor, privilege, grantable in acl:
            if grantor != role or grantee != role or grantable:
                raise ValueError
        if key in required and acl != {(role, role, "EXECUTE", False)}:
            raise ValueError
        defaults.add(key + (acl,))
    if not required <= keys:
        raise ValueError
    return frozenset(defaults)


def _iam_section(pins, roles):
    required = set(roles.values()) - {roles["schema_owner"], roles["definer"]}
    leaves = set()
    names = set()
    for role, arn in pins.iam:
        if role not in required or role in names or type(arn) is not str:
            raise ValueError
        fields = arn.split(":")
        if len(fields) != 6 or fields[0] != "arn" or fields[1] != "aws" or fields[2:4] != ["iam", ""]:
            raise ValueError
        account, path = fields[4:]
        if len(account) != 12 or not account.isascii() or not account.isdecimal():
            raise ValueError
        if not path.startswith("role/") or len(path.split("/")[-1]) > 64 or len(path[4:].rpartition("/")[0]) > 511:
            raise ValueError
        for segment in path.split("/"):
            if not segment or segment in (".", ".."):
                raise ValueError
            for character in segment:
                if not character.isascii() or (not character.isalnum() and character not in "_+=,.@-"):
                    raise ValueError
        names.add(role)
        leaf = path.split("/")[-1].casefold()
        if leaf in leaves:
            raise ValueError
        leaves.add(leaf)
    if names != required:
        raise ValueError
    return frozenset(pins.iam)


def _function_probes(pins, roles):
    if pins.functions != function_pins(roles["definer"]):
        raise ValueError
    known = function_contract()
    logical_names = set()
    signatures = set()
    result = []
    for logical, signature, owner, body_hash in pins.functions:
        if logical not in known or logical in logical_names or signature in signatures or owner != roles["definer"]:
            raise ValueError
        logical_names.add(logical)
        signatures.add(signature)
        name, _, pg_args = logical.partition("(")
        prefix = existing.DEFINER_SCHEMA + "." + name + "("
        if type(signature) is not str or not signature.startswith(prefix) or not signature.endswith(")"):
            raise ValueError
        arguments = signature[len(prefix):-1].split(", ")
        old_arguments = pg_args.removesuffix(")").split(", ")
        if len(arguments) != len(old_arguments):
            raise ValueError
        for actual, old in zip(arguments, old_arguments):
            if actual != old and (old, actual) != ("integer", "bigint"):
                raise ValueError
        if type(body_hash) is not str or len(body_hash) != 64:
            raise ValueError
        for digit in body_hash:
            if digit not in "0123456789abcdef":
                raise ValueError
        privileges = [(pins.public_probe_role, False)]
        for capability, role in roles.items():
            if capability != "definer":
                privileges.append((role, capability in known[logical]))
        result.append((signature, body_hash, tuple(privileges), owner))
    if logical_names != known.keys():
        raise ValueError
    return tuple(result)


def _compile_release(pins):
    roles = dict(pins.role_names)
    if len(roles) != len(pins.role_names):
        raise ValueError
    table_acl, column_acl = expected_table_acl(roles)
    attributes = _role_attributes(pins.role_attributes)
    managed = set(roles.values())
    public_probe = pins.public_probe_role
    if not is_role_name(public_probe) or public_probe in managed:
        raise ValueError
    managed.add(public_probe)
    if attributes.keys() != managed:
        raise ValueError
    for name, flags in attributes.items():
        login, inherit = flags[:2]
        if True in flags[2:]:
            raise ValueError
        if name == public_probe and (login or inherit):
            raise ValueError
        if name not in (public_probe, roles["schema_owner"], roles["definer"]) and not login:
            raise ValueError
    if attributes[roles["activation_verifier"]][1] is not False:
        raise ValueError
    system = _role_attributes(pins.system_roles)
    if "admin" not in system or managed & system.keys():
        raise ValueError
    memberships = set()
    membership_keys = set()
    for parent, child, grantor, admin in pins.system_memberships:
        key = (parent, child, grantor)
        if not set(key) <= system.keys():
            raise ValueError
        if type(admin) is not bool or parent == child or key in membership_keys:
            raise ValueError
        membership_keys.add(key)
        memberships.add(key + (admin,))

    schemas, schema_inventory, system_acl = _schema_sections(pins, roles, system)
    schema_names = set()
    for name, owner in schema_inventory:
        schema_names.add(name)
    if not {"pg_catalog", "information_schema"} <= schema_names:
        raise ValueError
    all_roles = managed | system.keys()
    settings = set()
    scopes = set()
    for database, role, entries in pins.role_settings:
        scope = (database, role)
        if type(database) is not int or database < 0 or role not in all_roles | {""} or scope in scopes:
            raise ValueError
        scopes.add(scope)
        keys = set()
        if type(entries) is not tuple or not entries:
            raise ValueError
        for entry in entries:
            if type(entry) is not str:
                raise ValueError
            name, marker, value = entry.partition("=")
            if not name or not marker or name in keys:
                raise ValueError
            keys.add(name)
        settings.add(scope + (entries,))

    inventory = table_inventory()
    sequences = identity_sequences()
    if len(inventory) != 54 or "clients_id_seq" not in sequences:
        raise ValueError
    inventory[JOURNAL_TABLE] = (
        ("step_name", "text", True), ("statement_sha256", "text", True),
        ("state", "text", True), ("changed_at", "timestamp", True),
    )
    owner = roles["schema_owner"]
    objects = set()
    columns = set()
    for table, definitions in inventory.items():
        objects.add(("public", table, "r", owner))
        for column, kind, required in definitions:
            columns.add(("public", table, column, owner))
    bindings = set()
    for sequence in sequences:
        bindings.add((sequence, "public", sequence.removesuffix("_id_seq"), "id", "d"))
        objects.add(("public", sequence, "S", owner))
    return {
        "sequence_owners": frozenset(bindings),
        "objects": frozenset(objects), "columns": frozenset(columns),
        "table_acl": table_acl, "column_acl": column_acl,
        "system_schema_acl": system_acl,
        "schemas": schemas, "schema_inventory": schema_inventory,
        "roles": frozenset(pins.role_attributes + pins.system_roles),
        "memberships": frozenset(memberships),
        "defaults": _default_section(pins, roles, all_roles, schema_names),
        "iam": _iam_section(pins, roles), "role_settings": frozenset(settings),
    }, _function_probes(pins, roles)


def validate_security_acl(cursor, deployment=None, *, engine=None):
    """Operator check. The runtime activation gate is independent."""
    try:
        pins = build_release(deployment, engine)
        sections, functions = _compile_release(pins)
        managed = dict(pins.role_names)
        managed["public_probe"] = pins.public_probe_role
    except (TypeError, ValueError, KeyError, AttributeError):
        pass
    else:
        return validate_catalog(cursor, sections, functions, tuple(managed.values()))
    raise DsqlSecurityValidationError(CONTRACT_ERROR)
