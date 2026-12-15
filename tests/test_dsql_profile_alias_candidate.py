"""Static checks for the unregistered DSQL Profile/Alias candidate."""

from carelog.database import dsql_profile_alias_candidate as candidate


def test_candidate_has_ordered_tables_and_async_alias_index():
    steps = candidate.build_steps()
    names = []
    for step in steps:
        names.append(step.name)
    assert names == [
        "profile_alias_create_organization_profile_guards",
        "profile_alias_create_organization_profile_grants",
        "profile_alias_create_organization_profile_revocations",
        "profile_alias_create_alias_lookup_keys",
        "profile_alias_clients_lookup_index",
    ]
    assert steps[-1].async_index is True
    assert "CREATE UNIQUE INDEX ASYNC" in steps[-1].statement


def test_candidate_does_not_change_postgres_migration_registry():
    from carelog.database import postgres_migrate

    for migration in postgres_migrate.MIGRATIONS:
        assert migration[2].__module__ != candidate.__name__
