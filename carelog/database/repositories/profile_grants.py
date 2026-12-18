"""Profile grants: operator writes, runtime reads only.

The operator changes the guard row before checking or writing a grant. Its
UPDATE serializes grants and revocations for one organization on PostgreSQL
and Aurora DSQL without an advisory lock.
"""

from carelog.profiles.policies import OrganizationProfilePolicy
from carelog.profiles.profile_types import ProfileType


def lock_profile_guard(cursor, organization_id: int) -> bool:
    if type(organization_id) is not int or not 1 <= organization_id <= 2**63 - 1:
        return False
    cursor.execute(
        "SELECT carelog_definer.lock_organization_profile_guards(%s::bigint)",
        (organization_id,),
    )
    row = cursor.fetchone()
    return type(row) is tuple and len(row) == 1 and type(row[0]) is int and row[0] >= 0


def load_profile_policy(cursor, organization_id: int) -> OrganizationProfilePolicy:
    cursor.execute(
        """
        SELECT g.profile_type
        FROM organization_profile_grants AS g
        WHERE g.organization_id = %s
          AND NOT EXISTS (
              SELECT 1 FROM organization_profile_revocations AS r
              WHERE r.grant_id = g.id
          )
        """,
        (organization_id,),
    )
    rows = cursor.fetchall()
    allowed = set()
    for row in rows:
        if row != (ProfileType.ALIAS.value,):
            raise RuntimeError("Invalid organization profile grant")
        if ProfileType.ALIAS in allowed:
            raise RuntimeError("Invalid organization profile grant")
        allowed.add(ProfileType.ALIAS)
    return OrganizationProfilePolicy(
        organization_id=organization_id,
        allowed_profiles=frozenset(allowed),
    )


def _lock_guard(cursor, organization_id: int) -> bool:
    cursor.execute(
        """
        INSERT INTO organization_profile_guards (organization_id)
        SELECT id FROM organizations WHERE id = %s
        ON CONFLICT DO NOTHING
        """,
        (organization_id,),
    )
    cursor.execute(
        """
        UPDATE organization_profile_guards
        SET fence_version = fence_version + 1
        WHERE organization_id = %s
        RETURNING organization_id
        """,
        (organization_id,),
    )
    return cursor.fetchone() is not None


def grant_alias_profile(cursor, organization_id: int, reference: str) -> int | None:
    if not _lock_guard(cursor, organization_id):
        return None
    cursor.execute(
        """
        INSERT INTO organization_profile_grants
            (organization_id, profile_type, generation, operator_reference)
        SELECT %s, 'alias',
               COALESCE(MAX(g.generation), 0) + 1, %s
        FROM organization_profile_grants AS g
        WHERE g.organization_id = %s
          AND g.profile_type = 'alias'
        HAVING NOT EXISTS (
              SELECT 1 FROM organization_profile_grants AS active
              WHERE active.organization_id = %s
                AND active.profile_type = 'alias'
                AND NOT EXISTS (
                    SELECT 1 FROM organization_profile_revocations AS r
                    WHERE r.grant_id = active.id
                )
          )
        RETURNING id
        """,
        (organization_id, reference, organization_id, organization_id),
    )
    rows = cursor.fetchall()
    if len(rows) == 0:
        return None
    if len(rows) != 1:
        raise RuntimeError("Invalid organization profile grant")
    return rows[0][0]


def revoke_alias_profile(cursor, organization_id: int, reference: str) -> int | None:
    if not _lock_guard(cursor, organization_id):
        return None
    cursor.execute(
        """
        INSERT INTO organization_profile_revocations (grant_id, operator_reference)
        SELECT g.id, %s
        FROM organization_profile_grants AS g
        WHERE g.organization_id = %s
          AND g.profile_type = 'alias'
          AND NOT EXISTS (
              SELECT 1 FROM organization_profile_revocations AS r
              WHERE r.grant_id = g.id
          )
        RETURNING grant_id
        """,
        (reference, organization_id),
    )
    rows = cursor.fetchall()
    if len(rows) == 0:
        return None
    if len(rows) != 1:
        raise RuntimeError("Invalid organization profile grant")
    return rows[0][0]
