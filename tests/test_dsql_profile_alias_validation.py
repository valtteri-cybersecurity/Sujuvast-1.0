"""Probe-contract unit tests; no claim of live DSQL privilege enforcement."""

import pytest

from carelog.database.dsql_baseline import DsqlBaselineError
from carelog.database.dsql_profile_alias_validation import profile_column_contract
from carelog.database.dsql_profile_alias_validation import validate_profile_alias_privileges


class PrivilegeCursor:
    def __init__(self, override=None, missing_sequence=False):
        self.override = override
        self.missing_sequence = missing_sequence
        self.rows = []
        self.contracts = dict(zip(("runtime", "operator"), profile_column_contract()))

    def execute(self, query, parameters=()):
        assert "pg_sequences" not in query
        if "FROM pg_class" in query:
            self.rows = [("other_id_seq",)]
            if not self.missing_sequence:
                self.rows.append(("clients_id_seq",))
            return
        role = parameters[0]
        result = False
        if "has_column_privilege" in query:
            table = parameters[1].removeprefix("public.")
            result = parameters[2] in self.contracts[role][table].get(parameters[3], ())
        elif "has_sequence_privilege" in query:
            result = parameters == ("runtime", "public.clients_id_seq", "USAGE")
        if self.override is not None and parameters == self.override[0]:
            result = self.override[1]
        self.rows = [(result,)]

    def fetchone(self):
        return self.rows[0]

    def fetchall(self):
        return self.rows


def test_exact_profile_capabilities_and_one_usage_only_sequence():
    validate_profile_alias_privileges(PrivilegeCursor(), "runtime", "operator")
    runtime, operator = profile_column_contract()
    assert operator["organization_profile_guards"]["SELECT"] == ("organization_id", "fence_version")
    for operations in runtime.values():
        assert set(operations) == {"SELECT"}
    for table in ("organization_profile_grants", "organization_profile_revocations", "alias_lookup_keys"):
        assert "UPDATE" not in operator[table]
        assert "DELETE" not in operator[table]


@pytest.mark.parametrize("override", [
    (("runtime", "public.organization_profile_grants", "INSERT"), True),
    (("runtime", "public.alias_lookup_keys", "wrapped_key", "SELECT"), False),
    (("operator", "public.organization_profile_guards", "fence_version", "SELECT"), False),
    (("operator", "public.organization_profile_grants", "generation", "UPDATE"), True),
    (("operator", "public.organization_profile_revocations", "DELETE"), True),
    (("runtime", "public.clients_id_seq", "USAGE"), False),
    (("runtime", "public.clients_id_seq", "UPDATE"), True),
    (("runtime", "public.other_id_seq", "USAGE"), True),
    (("operator", "public.clients_id_seq", "USAGE"), True),
])
def test_missing_or_excess_privilege_is_refused(override):
    with pytest.raises(DsqlBaselineError, match="Unexpected DSQL Profile privilege"):
        validate_profile_alias_privileges(PrivilegeCursor(override), "runtime", "operator")


def test_missing_sequence_and_combined_role_are_refused():
    with pytest.raises(DsqlBaselineError, match="Missing DSQL client identity sequence"):
        validate_profile_alias_privileges(PrivilegeCursor(missing_sequence=True), "runtime", "operator")
    with pytest.raises(DsqlBaselineError, match="must be separate"):
        validate_profile_alias_privileges(None, "runtime", "runtime")
