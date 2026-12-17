"""Tests for the server side gate of the business customer profile.

The database is never used: the connection, the authorization and every
repository are replaced. A refused operation must reach no repository at all.

The services run here under CARELOG_ENV=development with the policy
production-v1, which allows the same profiles as production. The tests of the
gate itself also use the production and staging runtime modes.
"""

import ast
import importlib
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from carelog.config.errors import ConfigurationError
from carelog.profiles.profile_types import CustomerOperation
from carelog.services.exceptions import CustomerProfileRefusedError
from carelog.services.profile_gate import PROFILE_REFUSED_ERROR
from carelog.services.profile_gate import require_business_profile
from tests.postgres_helpers import make_access

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SERVICES_DIRECTORY = PROJECT_ROOT / "carelog" / "services"
REPOSITORY_DIRECTORY = PROJECT_ROOT / "carelog" / "database" / "repositories"
REPOSITORY_PACKAGE = "carelog.database.repositories"

ORGANIZATION_ID = 1
USER_ID = 7
POLICY_VARIABLE = "CARELOG_CUSTOMER_PROFILE_POLICY"
CANARY = "gatecanary-55e1"

MONDAY = date(2026, 12, 7)
FIRST_DAY = date(2026, 12, 1)
LAST_DAY = date(2026, 12, 31)
LEG = {"start_location": "Start", "destination": "End", "distance_km": 1}

# Every operation that reads or writes person data: module, function and the
# arguments after the access value.
GATED_OPERATIONS = [
    ("clients", "add_client", (CANARY, "Surname")),
    ("clients", "get_client", (1,)),
    ("clients", "get_clients", ()),
    ("clients", "update_client", (1, {"first_name": CANARY})),
    ("trips", "add_trip", (1, "Start", "End")),
    ("trips", "get_trip", (1,)),
    ("trips", "get_trips", (1,)),
    ("trips", "update_trip", (1, {"destination": CANARY})),
    ("visit_trips", "save_visit_trip", (1, [LEG])),
    ("visit_trips", "get_visit_trip", (1,)),
    ("visit_trips", "get_visit_trip_details", (1,)),
    ("visits", "get_planned_visits", ()),
    ("visits", "get_week_visits", (MONDAY,)),
    ("reports", "get_revenue_report", (FIRST_DAY, LAST_DAY)),
    ("reports", "get_client_report", (FIRST_DAY, LAST_DAY)),
    ("reports", "get_monthly_summary", (2026, 12)),
]

# Not gated: they store no new content and return no person data.
UNGATED_OPERATIONS = [
    ("clients", "archive_client", (1,)),
    ("trips", "delete_trip", (1,)),
    ("reports", "get_work_hours_report", (FIRST_DAY, LAST_DAY)),
    ("reports", "get_mileage_report", (FIRST_DAY, LAST_DAY)),
]

# The repository modules that read or write person columns or route text.
PERSON_DATA_REPOSITORIES = {
    "archive_client",
    "insert_client",
    "insert_trip",
    "insert_visit_trip_leg",
    "select_client",
    "select_clients",
    "select_planned_visits",
    "select_trip",
    "select_trips",
    # Profile-neutral client state; keep under conservative gate audit.
    "select_visit_client_state",
    "select_visit_report_rows",
    "select_visit_trip_legs",
    "select_week_visits",
    "update_client",
    "update_trip",
}

# The repositories of the alias clients. Every statement is limited to alias
# rows, and only the alias store uses them.
ALIAS_REPOSITORIES = {
    "insert_alias_client",
    "select_alias_client",
    "select_alias_clients",
    "set_alias_client_archived",
    "update_alias_nickname",
}

# Service functions that use such a repository without the gate, and why.
EXEMPT_FUNCTIONS = {
    # Hides the client. Stores and returns nothing else.
    ("clients", "archive_client"),
    # Reads the client row only to refuse an archived client. Stores no
    # person field and returns none.
    ("visits", "add_planned_visit"),
    ("visits", "add_completed_visit"),
    # The callers gate these: see load_visit_report_rows with_client_names.
    ("reports", "get_work_hours_report"),
    ("reports", "get_mileage_report"),
}


class RepositoryReached(Exception):
    pass


class FakeCursor:
    def execute(self, sql, parameters=None):
        # The statement timeout of run_protected_transaction.
        pass

    def close(self):
        pass


class FakeConnection:
    def cursor(self):
        return FakeCursor()

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


def fake_connection():
    return FakeConnection()


def fake_authorization(cursor, access):
    return {"id": USER_ID, "organization_id": access.organization_id, "role": "admin"}


def prepare_service(monkeypatch, module_name: str) -> tuple:
    """Return the service module and the list of the repository calls."""
    module = importlib.import_module("carelog.services." + module_name)
    calls = []

    def reached(*args, **kwargs):
        calls.append(True)
        raise RepositoryReached()

    for name, value in list(vars(module).items()):
        source = getattr(value, "__module__", "")
        if callable(value) and str(source).startswith(REPOSITORY_PACKAGE + "."):
            monkeypatch.setattr(module, name, reached)

    monkeypatch.setattr(module, "get_postgres_connection", fake_connection)
    for name in ("authorize_read", "authorize_write"):
        if hasattr(module, name):
            monkeypatch.setattr(module, name, fake_authorization)
    return module, calls


def run_operation(module, function_name: str, args: tuple) -> None:
    function = getattr(module, function_name)
    function(make_access(USER_ID, ORGANIZATION_ID), *args)


@pytest.mark.parametrize(("module_name", "function_name", "args"), GATED_OPERATIONS)
def test_production_policy_refuses_before_any_repository(
    monkeypatch, module_name, function_name, args
):
    module, calls = prepare_service(monkeypatch, module_name)
    monkeypatch.setenv(POLICY_VARIABLE, "production-v1")

    with pytest.raises(CustomerProfileRefusedError) as caught:
        run_operation(module, function_name, args)

    assert str(caught.value) == PROFILE_REFUSED_ERROR
    assert calls == []


@pytest.mark.parametrize(("module_name", "function_name", "args"), GATED_OPERATIONS)
def test_development_policy_reaches_the_repository(
    monkeypatch, module_name, function_name, args
):
    # The control of the test above: the same call does reach the data when
    # the policy allows the business profile.
    module, calls = prepare_service(monkeypatch, module_name)
    monkeypatch.setenv(POLICY_VARIABLE, "development")

    with pytest.raises(RepositoryReached):
        run_operation(module, function_name, args)

    assert calls == [True]


@pytest.mark.parametrize(("module_name", "function_name", "args"), GATED_OPERATIONS)
@pytest.mark.parametrize("policy", [None, "", "Development", "alias", "person"])
def test_missing_or_unknown_policy_refuses(
    monkeypatch, module_name, function_name, args, policy
):
    module, calls = prepare_service(monkeypatch, module_name)
    if policy is None:
        monkeypatch.delenv(POLICY_VARIABLE, raising=False)
    else:
        monkeypatch.setenv(POLICY_VARIABLE, policy)

    with pytest.raises(ConfigurationError):
        run_operation(module, function_name, args)

    assert calls == []


@pytest.mark.parametrize(("module_name", "function_name", "args"), UNGATED_OPERATIONS)
def test_operations_without_person_data_stay_available(
    monkeypatch, module_name, function_name, args
):
    module, calls = prepare_service(monkeypatch, module_name)
    monkeypatch.setenv(POLICY_VARIABLE, "production-v1")

    with pytest.raises(RepositoryReached):
        run_operation(module, function_name, args)

    assert calls == [True]


@pytest.mark.parametrize("mode", ["production", "staging"])
@pytest.mark.parametrize("operation", list(CustomerOperation))
def test_production_modes_refuse_every_operation(monkeypatch, mode, operation):
    monkeypatch.setenv("CARELOG_ENV", mode)
    monkeypatch.setenv(POLICY_VARIABLE, "production-v1")

    with pytest.raises(CustomerProfileRefusedError):
        require_business_profile(ORGANIZATION_ID, operation)


@pytest.mark.parametrize("mode", ["production", "staging"])
def test_production_modes_cannot_select_the_development_policy(monkeypatch, mode):
    monkeypatch.setenv("CARELOG_ENV", mode)
    monkeypatch.setenv(POLICY_VARIABLE, "development")

    with pytest.raises(ConfigurationError):
        require_business_profile(ORGANIZATION_ID, CustomerOperation.READ)


@pytest.mark.parametrize("operation", list(CustomerOperation))
def test_development_policy_allows_every_business_operation(monkeypatch, operation):
    monkeypatch.setenv(POLICY_VARIABLE, "development")

    assert require_business_profile(ORGANIZATION_ID, operation) is None


@pytest.mark.parametrize("operation", ["read", None, 1])
def test_unknown_operation_is_refused(monkeypatch, operation):
    monkeypatch.setenv(POLICY_VARIABLE, "development")

    with pytest.raises(CustomerProfileRefusedError):
        require_business_profile(ORGANIZATION_ID, operation)


# No new way around the gate


def words_of_repository(path: Path) -> bool:
    text = path.read_text(encoding="utf-8")
    words = (
        "first_name",
        "last_name",
        "street_address",
        "start_location",
        "destination",
        "FROM clients",
        "JOIN clients",
        "INTO clients",
        "UPDATE clients",
    )
    for word in words:
        if word in text:
            return True
    return False


def test_the_list_of_person_data_repositories_is_complete():
    found = set()
    for path in REPOSITORY_DIRECTORY.glob("*.py"):
        if words_of_repository(path):
            found.add(path.stem)

    assert found == PERSON_DATA_REPOSITORIES | ALIAS_REPOSITORIES


@pytest.mark.parametrize("name", sorted(ALIAS_REPOSITORIES))
def test_alias_repositories_touch_only_alias_rows_of_one_organization(name):
    text = (REPOSITORY_DIRECTORY / (name + ".py")).read_text(encoding="utf-8")
    statements = text.count("UPDATE clients") + text.count("FROM clients")
    if "INSERT INTO clients" in text:
        assert "'alias'" in text
    else:
        assert statements >= 1
        assert text.count("profile_type = 'alias'") == statements
        assert text.count("organization_id = %s") == statements


def test_only_the_alias_store_uses_the_alias_repositories():
    users = set()
    for path in (PROJECT_ROOT / "carelog").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for name in ALIAS_REPOSITORIES:
            if "repositories." + name + " import" in text:
                users.add(str(path.relative_to(PROJECT_ROOT)))

    assert users == {
        "carelog/services/alias_store.py",
        "carelog/database/repositories/select_alias_clients.py",
    }


def person_data_names(tree: ast.Module) -> set:
    """Return the names that a service imports from such a repository."""
    names = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        if node.module is None:
            continue
        if not node.module.startswith(REPOSITORY_PACKAGE + "."):
            continue
        if node.module.split(".")[-1] not in PERSON_DATA_REPOSITORIES:
            continue
        for alias in node.names:
            # ALLOWED_FIELDS is a constant, not a database call.
            if alias.name.isupper():
                continue
            names.add(alias.asname or alias.name)
    return names


def used_names(function: ast.FunctionDef) -> set:
    names = set()
    for node in ast.walk(function):
        if isinstance(node, ast.Name):
            names.add(node.id)
    return names


def test_every_service_that_uses_person_data_is_gated():
    ungated = []
    checked = 0
    for path in sorted(SERVICES_DIRECTORY.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        repository_names = person_data_names(tree)
        if not repository_names:
            continue
        for node in tree.body:
            if not isinstance(node, ast.FunctionDef):
                continue
            names = used_names(node)
            if not names & repository_names:
                continue
            checked = checked + 1
            if (path.stem, node.name) in EXEMPT_FUNCTIONS:
                continue
            if "require_business_profile" not in names:
                ungated.append((path.stem, node.name))

    assert checked > 10
    assert ungated == []


# Clear free text about a customer (visit descriptions and notes, note
# history, expense descriptions) is refused on the server under production-v1


FREE_TEXT_WRITES = [
    (
        "visits",
        "add_planned_visit",
        (),
        {"client_id": 1, "service_id": 1, "planned_date": FIRST_DAY, "description": CANARY},
    ),
    (
        "visits",
        "add_planned_visit",
        (),
        {"client_id": 1, "service_id": 1, "planned_date": FIRST_DAY, "note": CANARY},
    ),
    (
        "visits",
        "add_completed_visit",
        (),
        {"client_id": 1, "service_id": 1, "completed_date": FIRST_DAY, "note": CANARY},
    ),
    ("visits", "update_visit", (1, {"description": CANARY}), {}),
    ("visits", "complete_visit", (1,), {"note": CANARY}),
    ("visit_notes", "add_visit_note", (1, CANARY), {}),
    ("visit_notes", "update_visit_note", (1, CANARY), {}),
    (
        "expenses",
        "add_expense",
        (FIRST_DAY, Decimal("5.00"), "company"),
        {"description": CANARY},
    ),
    ("expenses", "update_expense", (1, {"description": CANARY}), {}),
]

# The same writes without a new text: they are not refused by the gate.
WRITES_WITHOUT_TEXT = [
    ("visits", "add_planned_visit", (), {"client_id": 1, "service_id": 1, "planned_date": FIRST_DAY}),
    ("visits", "update_visit", (1, {"description": None}), {}),
    ("visits", "complete_visit", (1,), {}),
    ("expenses", "add_expense", (FIRST_DAY, Decimal("5.00"), "company"), {}),
    ("expenses", "update_expense", (1, {"description": None}), {}),
]


def run_with_keywords(module, function_name, args, keywords):
    function = getattr(module, function_name)
    function(make_access(USER_ID, ORGANIZATION_ID), *args, **keywords)


@pytest.mark.parametrize(("module_name", "function_name", "args", "keywords"), FREE_TEXT_WRITES)
def test_production_policy_refuses_clear_free_text_before_any_repository(
    monkeypatch, module_name, function_name, args, keywords
):
    module, calls = prepare_service(monkeypatch, module_name)
    monkeypatch.setenv(POLICY_VARIABLE, "production-v1")

    with pytest.raises(CustomerProfileRefusedError) as caught:
        run_with_keywords(module, function_name, args, keywords)

    assert str(caught.value) == PROFILE_REFUSED_ERROR
    assert CANARY not in str(caught.value)
    assert calls == []


@pytest.mark.parametrize(("module_name", "function_name", "args", "keywords"), FREE_TEXT_WRITES)
def test_development_policy_lets_free_text_through_the_gate(
    monkeypatch, module_name, function_name, args, keywords
):
    module, calls = prepare_service(monkeypatch, module_name)
    monkeypatch.setenv(POLICY_VARIABLE, "development")

    try:
        run_with_keywords(module, function_name, args, keywords)
    except CustomerProfileRefusedError:
        pytest.fail("the gate refused under the development policy")
    except Exception:
        # The fake database stops the operation later; only the gate matters.
        pass


@pytest.mark.parametrize(("module_name", "function_name", "args", "keywords"), WRITES_WITHOUT_TEXT)
def test_writes_without_a_new_text_are_not_refused_by_the_gate(
    monkeypatch, module_name, function_name, args, keywords
):
    module, calls = prepare_service(monkeypatch, module_name)
    monkeypatch.setenv(POLICY_VARIABLE, "production-v1")

    try:
        run_with_keywords(module, function_name, args, keywords)
    except CustomerProfileRefusedError:
        pytest.fail("a write without a new text was refused")
    except Exception:
        pass


def test_every_free_text_write_of_the_services_is_gated():
    # A tripwire: a service function that validates a free text must also
    # call the gate.
    validators = (
        "validate_description",
        "validate_optional_note",
        "validate_note_content",
        "validate_expense_description",
    )
    ungated = []
    for name in ("visits", "visit_notes", "expenses"):
        path = SERVICES_DIRECTORY / (name + ".py")
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if not isinstance(node, ast.FunctionDef):
                continue
            if node.name.startswith("validate_") or node.name.startswith("_validate"):
                continue
            names = used_names(node)
            uses_text = False
            for validator in validators:
                if validator in names:
                    uses_text = True
            # update_visit and update_expense validate in a helper or a loop.
            if node.name in ("update_visit", "update_expense"):
                uses_text = True
            if uses_text and "require_plaintext_free_text" not in names:
                ungated.append((name, node.name))

    assert ungated == []
