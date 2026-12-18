"""Read-only, unverified Phase 0 catalog probes and exact comparison."""

from hashlib import sha256
from types import MappingProxyType


class DsqlSecurityValidationError(RuntimeError):
    pass


SCHEMAS = "('public', 'carelog_definer')"
# Index ACLs are not independent grants. Every other relation kind is checked.
RELATIONS = "AND c.relkind NOT IN ('i', 'I')"
CATALOG_QUERIES = MappingProxyType({
    "objects": f"""
        SELECT n.nspname, c.relname, c.relkind, r.rolname, c.relacl::text[]
        FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        LEFT JOIN pg_catalog.pg_roles r ON r.oid=c.relowner
        WHERE n.nspname IN {SCHEMAS} {RELATIONS}
    """,
    "sequence_owners": """
        SELECT seq.relname, ns.nspname, tab.relname, a.attname, a.attidentity
        FROM pg_catalog.pg_class seq
        JOIN pg_catalog.pg_namespace sn ON sn.oid = seq.relnamespace
        LEFT JOIN pg_catalog.pg_depend d ON d.objid = seq.oid
            AND d.classid = 'pg_catalog.pg_class'::regclass
            AND d.refclassid = 'pg_catalog.pg_class'::regclass AND d.deptype = 'i'
        LEFT JOIN pg_catalog.pg_class tab ON tab.oid = d.refobjid
        LEFT JOIN pg_catalog.pg_namespace ns ON ns.oid = tab.relnamespace
        LEFT JOIN pg_catalog.pg_attribute a ON a.attrelid = tab.oid AND a.attnum = d.refobjsubid
        WHERE sn.nspname = 'public' AND seq.relkind = 'S'
    """,
    "columns": f"""
        SELECT n.nspname, c.relname, a.attname, r.rolname, a.attacl::text[]
        FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        LEFT JOIN pg_catalog.pg_roles r ON r.oid=c.relowner
        JOIN pg_catalog.pg_attribute a ON a.attrelid=c.oid
        WHERE n.nspname IN {SCHEMAS} AND c.relkind='r' AND a.attnum>0 AND NOT a.attisdropped
    """,
    "schemas": f"""
        SELECT n.nspname, r.rolname, n.nspacl::text[]
        FROM pg_catalog.pg_namespace n LEFT JOIN pg_catalog.pg_roles r ON r.oid=n.nspowner
        WHERE n.nspname IN {SCHEMAS}
    """,
    "schema_inventory": """
        SELECT n.nspname, r.rolname FROM pg_catalog.pg_namespace n
        LEFT JOIN pg_catalog.pg_roles r ON r.oid=n.nspowner
    """,
    "system_schema_acl": f"""
        SELECT n.nspname, r.rolname, n.nspacl::text[]
        FROM pg_catalog.pg_namespace n LEFT JOIN pg_catalog.pg_roles r ON r.oid=n.nspowner
        WHERE n.nspname NOT IN {SCHEMAS}
    """,
    "roles": """
        SELECT rolname, rolcanlogin, rolinherit, rolsuper, rolcreatedb,
            rolcreaterole, rolreplication, rolbypassrls FROM pg_catalog.pg_roles
    """,
    "memberships": """
        SELECT p.rolname, c.rolname, g.rolname, m.admin_option
        FROM pg_catalog.pg_auth_members m
        LEFT JOIN pg_catalog.pg_roles p ON p.oid=m.roleid
        LEFT JOIN pg_catalog.pg_roles c ON c.oid=m.member
        LEFT JOIN pg_catalog.pg_roles g ON g.oid=m.grantor
    """,
    "defaults": """
        SELECT r.rolname, CASE WHEN d.defaclnamespace=0 THEN '' ELSE n.nspname END,
            d.defaclobjtype, d.defaclacl::text[]
        FROM pg_catalog.pg_default_acl d
        LEFT JOIN pg_catalog.pg_roles r ON r.oid=d.defaclrole
        LEFT JOIN pg_catalog.pg_namespace n ON n.oid=d.defaclnamespace
    """,
    "iam": "SELECT pg_role_name, arn FROM sys.iam_pg_role_mappings",
    "role_settings": """
        SELECT s.setdatabase::bigint, CASE WHEN s.setrole=0 THEN '' ELSE r.rolname END, s.setconfig
        FROM pg_catalog.pg_db_role_setting s LEFT JOIN pg_catalog.pg_roles r ON r.oid=s.setrole
    """,
})
MEMBERSHIP_QUERY = """
    SELECT other.rolname,
           pg_catalog.pg_has_role(%s, other.oid, 'MEMBER'),
           CASE WHEN other.rolsuper THEN FALSE
                ELSE pg_catalog.pg_has_role(other.oid, %s, 'MEMBER') END
    FROM pg_catalog.pg_roles other WHERE other.rolname <> %s
"""
FUNCTION_ID_QUERY = "SELECT pg_catalog.to_regprocedure(%s)::oid"
FUNCTION_NAMESPACE_QUERY = """
    SELECT d.objid, n.nspname
    FROM pg_catalog.pg_depend d
    LEFT JOIN pg_catalog.pg_namespace n ON n.oid = d.refobjid
    WHERE d.classid = 'pg_catalog.pg_proc'::regclass
      AND d.refclassid = 'pg_catalog.pg_namespace'::regclass
"""
FUNCTION_ROLES_QUERY = """
    SELECT d.objid, d.deptype, r.rolname
    FROM pg_catalog.pg_shdepend d
    LEFT JOIN pg_catalog.pg_roles r ON r.oid = d.refobjid
    WHERE d.classid = 'pg_catalog.pg_proc'::regclass
      AND d.refclassid = 'pg_catalog.pg_authid'::regclass
"""
FUNCTION_BODY_QUERY = "SELECT pg_catalog.pg_get_functiondef(pg_catalog.to_regprocedure(%s))"
FUNCTION_PRIVILEGE_QUERY = "SELECT pg_catalog.has_function_privilege(%s, pg_catalog.to_regprocedure(%s), %s)"

ACL_CODES = MappingProxyType({
    "r": "arwdDxt", "S": "rwU", "column": "arwx", "n": "UC", "f": "X", "T": "U",
})
PRIVILEGES = MappingProxyType({
    "a": "INSERT", "r": "SELECT", "w": "UPDATE", "d": "DELETE", "D": "TRUNCATE",
    "x": "REFERENCES", "t": "TRIGGER", "U": "USAGE", "C": "CREATE", "X": "EXECUTE",
})
ERROR = "DSQL security catalog validation failed"
LIVE_APPROVAL_ERROR = "DSQL live security approval missing"


def is_role_name(value):
    # This release accepts unquoted ASCII identifiers only.
    if type(value) is not str or not value or len(value) > 63 or value == "public":
        return False
    if value[0] not in "abcdefghijklmnopqrstuvwxyz_":
        return False
    for character in value:
        if character not in "abcdefghijklmnopqrstuvwxyz_0123456789":
            return False
    return True


def parse_acl(items, kind):
    """Parse text[] aclitems into (grantee, grantor, privilege, grantable)."""
    if type(items) is not tuple and type(items) is not list:
        raise ValueError
    found = set()
    parties = set()
    for item in items:
        if type(item) is not str or item.count("=") != 1 or item.count("/") != 1:
            raise ValueError
        grantee, _, grant = item.partition("=")
        codes, _, grantor = grant.partition("/")
        if not is_role_name(grantor) or (grantee and not is_role_name(grantee)) or not codes:
            raise ValueError
        _add_row(parties, (grantee, grantor))
        seen = set()
        index = 0
        while index < len(codes):
            code = codes[index]
            if code not in ACL_CODES[kind] or code in seen:
                raise ValueError
            seen.add(code)
            index += 1
            grantable = index < len(codes) and codes[index] == "*"
            if grantable:
                index += 1
            entry = (grantee or "PUBLIC", grantor, PRIVILEGES[code], grantable)
            if entry in found:
                raise ValueError
            found.add(entry)
    return frozenset(found)


def _relation_privileges(items, kind, owner):
    # NULL means the built-in owner-only default for tables/sequences and no
    # column grants. Schema/function defaults are handled separately.
    if items is None:
        return ()
    result = []
    owner_privileges = set()
    for grantee, grantor, privilege, grantable in parse_acl(items, kind):
        if grantor != owner or grantable:
            raise ValueError
        if grantee == owner:
            owner_privileges.add(privilege)
        else:
            result.append((grantee, privilege, grantable))
    expected_owner = set()
    if kind != "column":
        for code in ACL_CODES[kind]:
            expected_owner.add(PRIVILEGES[code])
    if owner_privileges != expected_owner:
        raise ValueError
    return result


def _add_row(section, row):
    if row in section:
        raise ValueError
    section.add(row)


def _read_catalog(cursor):
    result = {"table_acl": set(), "column_acl": set()}
    for section, query in CATALOG_QUERIES.items():
        rows = set()
        cursor.execute(query)
        for row in cursor.fetchall():
            if type(row) is not tuple:
                raise ValueError
            if section in ("objects", "columns"):
                prefix = row[:-2]
                owner, acl = row[-2:]
                kind = "column"
                acl_section = "column_acl"
                acl_prefix = prefix
                if section == "objects":
                    kind = prefix[2]
                    acl_section = "table_acl"
                    acl_prefix = prefix[:2]
                _add_row(rows, prefix + (owner,))
                for grant in _relation_privileges(acl, kind, owner):
                    _add_row(result[acl_section], acl_prefix + grant)
            elif section == "system_schema_acl":
                # Preserve the difference between a built-in NULL default
                # and an explicit empty ACL.
                if row[-1] is None:
                    _add_row(rows, row[:-1] + (True, frozenset()))
                else:
                    _add_row(rows, row[:-1] + (False, parse_acl(row[-1], "n")))
            elif section in ("schemas", "defaults"):
                kind = "n"
                if section == "defaults":
                    kind = row[2]
                _add_row(rows, row[:-1] + (parse_acl(row[-1], kind),))
            elif section == "role_settings":
                settings = row[-1]
                if type(settings) is not list or not settings:
                    raise ValueError
                for entry in settings:
                    if type(entry) is not str:
                        raise ValueError
                _add_row(rows, row[:-1] + (tuple(settings),))
            else:
                _add_row(rows, row)
        result[section] = rows
    return result


def typed_value(value):
    """Include concrete types in comparisons, including nested ACL values."""
    if type(value) is tuple:
        return (tuple, tuple(map(typed_value, value)))
    if type(value) is frozenset:
        return (frozenset, frozenset(map(typed_value, value)))
    if type(value) in (str, bool, int):
        return (type(value), value)
    raise ValueError


def _read_scalar(cursor, query, parameters, result_type):
    cursor.execute(query, parameters)
    rows = cursor.fetchall()
    if len(rows) != 1 or type(rows[0]) is not tuple or len(rows[0]) != 1:
        raise ValueError
    value = rows[0][0]
    if type(value) is not result_type:
        raise ValueError
    return value


def _validate_functions(cursor, functions):
    # Every signature must resolve to a distinct object, with both a
    # namespace dependency and an owner dependency. Check the reverse
    # direction too, including overloads and functions in other schemas.
    namespaces = set()
    dependencies = set()
    for signature, expected_hash, privileges, owner in functions:
        oid = _read_scalar(cursor, FUNCTION_ID_QUERY, (signature,), int)
        if oid <= 0:
            raise ValueError
        _add_row(namespaces, (oid, signature.partition(".")[0]))
        _add_row(dependencies, (oid, "o", owner))
        body = _read_scalar(cursor, FUNCTION_BODY_QUERY, (signature,), str)
        if not body or sha256(body.encode("utf-8")).hexdigest() != expected_hash:
            raise ValueError
        for role, can_execute in privileges:
            if can_execute:
                _add_row(dependencies, (oid, "a", role))
            for privilege, expected in (("EXECUTE", can_execute), ("EXECUTE WITH GRANT OPTION", False)):
                result = _read_scalar(cursor, FUNCTION_PRIVILEGE_QUERY, (role, signature, privilege), bool)
                if result is not expected:
                    raise ValueError
    for query, expected_rows in (
        (FUNCTION_NAMESPACE_QUERY, namespaces), (FUNCTION_ROLES_QUERY, dependencies),
    ):
        cursor.execute(query)
        actual = set()
        for row in cursor.fetchall():
            _add_row(actual, typed_value(row))
        if actual != set(map(typed_value, expected_rows)):
            raise ValueError


def _validate_memberships(cursor, roles, managed):
    # A filtered pg_auth_members can look identical to an empty catalog.
    # Require an independent bidirectional check for every managed role.
    names = set()
    for row in roles:
        names.add(row[0])
    for name in managed:
        cursor.execute(MEMBERSHIP_QUERY, (name, name, name))
        seen = set()
        for other, member_of, has_member in cursor.fetchall():
            if member_of is not False or has_member is not False:
                raise ValueError
            _add_row(seen, other)
        if seen != names - {name}:
            raise ValueError


def validate_catalog(cursor, sections, functions, managed=()):
    """Compare probe output. Caller expectations confer no activation authority."""
    try:
        actual = _read_catalog(cursor)
        if actual.keys() != sections.keys():
            raise ValueError
        for name, rows in actual.items():
            if type(sections[name]) is not frozenset:
                raise ValueError
            if frozenset(map(typed_value, rows)) != frozenset(map(typed_value, sections[name])):
                raise ValueError
        _validate_memberships(cursor, sections["roles"], managed)
        if functions:
            _validate_functions(cursor, functions)
        return True
    except Exception:
        # Never chain driver details, row contents, function bodies or ARNs.
        pass
    raise DsqlSecurityValidationError(ERROR)


def require_dsql_activation():
    """Runtime C4 gate. No approved live security release is available."""
    raise DsqlSecurityValidationError(LIVE_APPROVAL_ERROR)
