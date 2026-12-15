"""Static time-safety tripwire of the authentication code (SEC-V1-04D-R2C).

The defects of R2C (a logout that judged expiry on another clock than the
validation, and a time that was read before a retried transaction) were both
"a time source that was used in a security decision without anybody asking
where it came from". This test makes every time use of the authentication
code a reviewed, classified fact. A NEW time use, a removed one, a changed
count or a new file with a time use fails here until a person has looked at
it and written down what it is for. It forces a review of each new time use,
nothing more: it does not prove that a classification is correct.

What is scanned (by directory listing, so a new file is seen at once):
carelog/database/repositories/*.py, carelog/security/*.py,
carelog/services/*.py, carelog/api/*.py, carelog/api/v1/routers/*.py, and the
files carelog/config/operation_budget.py,
carelog/database/postgres_connection.py and
carelog/database/workload_credentials.py. Excluded on purpose:
carelog/database/postgres_migrations/ (v001-v022 are released and v023/v024
are pinned by hash tests; column defaults, triggers and definer bodies live
there).

Scanner 1 (SQL): every string constant that is not a docstring is split into
identifiers with a character loop, and the identifiers current_timestamp,
clock_timestamp, transaction_timestamp, statement_timestamp, localtimestamp,
localtime, current_time, current_date, timeofday and now( are counted (exact,
case-insensitive; localtimestamp is not also counted as localtime).

Scanner 2 (Python): with ast, per enclosing function (nested functions are
qualified, for example "issue_session.work"): calls of read_clock,
system_clock, _now, get_step_bounds, get_time_step, find_matching_step and
to_database_time, a parameter named clock that is called, datetime.now,
datetime.utcnow, datetime.today, date.today, time.time, time.time_ns,
time.monotonic and time.perf_counter (also as a plain reference such as a
default argument), a parameter named monotonic that is called, and
self._monotonic().

Scanner 3 (time read before a blocking operation): in a function that passes a
nested function to a call (a transaction runner such as _run_with_retries or
run_protected_transaction), a name that is assigned in the outer body from a
clock call (or from another such name, or a parameter named now, database_now
or cutoff) and that is loaded inside the nested function is a "captured
pre-transaction time". Such a capture can go stale during the connect, a retry
pause or a lock wait. The allowed captures are a separate table with a
reason. issue_session and issue_step_up_proof must have none.

Classification table TIME_USES: path -> function -> list of
(token, count, class, reason). The classes are listed in CLASSES. The test
fails on an unclassified occurrence, a count mismatch, a stale entry, an empty
reason, an unknown class and a file with occurrences but no entry. GUARD is
only for a call whose value is discarded (an expression statement),
BUDGET_MONOTONIC only for the monotonic clock of a budget. A fixed list of
files must contain no SQL time token at all (TIME_FREE), and the repositories
that R2B fixed plus select_session_state.py may read only clock_timestamp in
their decision statements.

Honest limits. This is a syntax scan. It cannot prove the ORDER of a clock
reading against the locks inside ONE SQL statement; it does not see dynamic or
concatenated SQL, aliased imports or getattr; a time that is carried in an
object or across calls is not followed; the DIRECTION of a Python comparison
is not checked; column defaults, triggers and the definer functions of the
migrations are out of scope; and real clock skew between machines is not
modelled (the behavioural tests of tests/test_auth_clock_skew_attacks.py do
that). It is a tripwire for review, not a proof.
"""

import ast
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent

SCOPE_DIRECTORIES = (
    "carelog/database/repositories",
    "carelog/security",
    "carelog/services",
    "carelog/api",
    "carelog/api/v1/routers",
)
SCOPE_FILES = (
    "carelog/config/operation_budget.py",
    "carelog/database/postgres_connection.py",
    "carelog/database/workload_credentials.py",
)

SQL_TOKENS = (
    "current_timestamp",
    "clock_timestamp",
    "transaction_timestamp",
    "statement_timestamp",
    "localtimestamp",
    "localtime",
    "current_time",
    "current_date",
    "timeofday",
    "now",
)
PY_CALL_NAMES = (
    "read_clock",
    "system_clock",
    "_now",
    "get_step_bounds",
    "get_time_step",
    "find_matching_step",
    "to_database_time",
)
PY_DOTTED_NAMES = (
    "datetime.now",
    "datetime.utcnow",
    "datetime.today",
    "date.today",
    "time.time",
    "time.time_ns",
    "time.monotonic",
    "time.perf_counter",
)
# The calls that READ a clock (as opposed to converting or deriving from a
# time). Scanner 3 starts from these.
CLOCK_SOURCE_NAMES = ("read_clock", "system_clock", "_now", "clock")
CLOCK_SOURCE_DOTTED = (
    "datetime.now",
    "datetime.utcnow",
    "datetime.today",
    "date.today",
    "time.time",
    "time.time_ns",
)
TIME_PARAMETER_NAMES = ("now", "database_now", "cutoff")
TIME_DERIVING_CALLS = ("to_database_time", "get_step_bounds", "get_time_step")
MONOTONIC_TOKENS = (
    "time.monotonic",
    "time.perf_counter",
    "monotonic()",
    "self._monotonic()",
)

CLASSES = (
    "DECISION_DB_FRESH",
    "DB_READING_RETURNED",
    "DECISION_APP_IN_BODY",
    "GUARD",
    "FAIL_CLOSED_STALE",
    "STAMP",
    "CLEANUP",
    "RATE_WINDOW",
    "BUDGET_MONOTONIC",
    "PRE_READ_NOT_AUTHORITATIVE",
    "PASS_THROUGH",
    "BUSINESS",
)

MODULE_FUNCTION = "<module>"


# THE SCANNERS (pure functions of a source text, so the controls can feed
# synthetic sources without writing a file)


def list_scope(root):
    # Relative paths (with "/") of every file in scope, sorted
    found = []
    for directory in SCOPE_DIRECTORIES:
        folder = root / directory
        if not folder.is_dir():
            continue
        for entry in sorted(folder.iterdir()):
            if entry.is_file() and entry.name.endswith(".py"):
                found.append(directory + "/" + entry.name)
    for relative in SCOPE_FILES:
        if (root / relative).is_file():
            found.append(relative)
    return sorted(found)


def split_identifiers(text):
    # Identifiers of a text, in order, with the character that follows the
    # identifier after skipping spaces ("" at the end of the text)
    identifiers = []
    length = len(text)
    index = 0
    while index < length:
        character = text[index]
        starts = character.isalpha() or character == "_"
        if not starts:
            index = index + 1
            continue
        end = index
        while end < length:
            inner = text[end]
            if inner.isalnum() or inner == "_":
                end = end + 1
            else:
                break
        look = end
        while look < length and text[look] in " \t\r\n":
            look = look + 1
        following = ""
        if look < length:
            following = text[look]
        identifiers.append((text[index:end].lower(), following))
        index = end
    return identifiers


def sql_token_counts(text):
    # token -> count for one string constant. "now" counts only before "(".
    counts = {}
    for name, following in split_identifiers(text):
        if name not in SQL_TOKENS:
            continue
        if name == "now" and following != "(":
            continue
        counts[name] = counts.get(name, 0) + 1
    return counts


def dotted_name(node):
    # "a.b" for Name.attribute, else ""
    if isinstance(node, ast.Attribute):
        if isinstance(node.value, ast.Name):
            return node.value.id + "." + node.attr
    return ""


class Occurrence:
    def __init__(self, function, token, kind, line, statement):
        self.function = function
        self.token = token
        self.kind = kind
        self.line = line
        self.statement = statement


class TimeVisitor(ast.NodeVisitor):
    def __init__(self, tree):
        self.stack = []
        self.parameters = []
        self.found = []
        self.docstrings = set()
        self.statement_calls = set()
        self.call_functions = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                body = node.body
                if len(body) > 0:
                    first = body[0]
                    if isinstance(first, ast.Expr):
                        if isinstance(first.value, ast.Constant):
                            self.docstrings.add(id(first.value))
            if isinstance(node, ast.Expr):
                if isinstance(node.value, ast.Call):
                    self.statement_calls.add(id(node.value))

    def current(self):
        if len(self.stack) == 0:
            return MODULE_FUNCTION
        return ".".join(self.stack)

    def is_parameter(self, name):
        for names in self.parameters:
            if name in names:
                return True
        return False

    def add(self, token, kind, node, statement=False):
        self.found.append(Occurrence(self.current(), token, kind, node.lineno, statement))

    def visit_ClassDef(self, node):
        self.stack.append(node.name)
        self.parameters.append(set())
        self.generic_visit(node)
        self.parameters.pop()
        self.stack.pop()

    def visit_FunctionDef(self, node):
        names = set()
        arguments = node.args
        for argument in arguments.posonlyargs + arguments.args + arguments.kwonlyargs:
            names.add(argument.arg)
        self.stack.append(node.name)
        self.parameters.append(names)
        self.generic_visit(node)
        self.parameters.pop()
        self.stack.pop()

    def visit_AsyncFunctionDef(self, node):
        self.visit_FunctionDef(node)

    def visit_Constant(self, node):
        if type(node.value) is not str:
            return
        if id(node) in self.docstrings:
            return
        counts = sql_token_counts(node.value)
        for token in sorted(counts.keys()):
            index = 0
            while index < counts[token]:
                self.add(token, "sql", node)
                index = index + 1

    def visit_Call(self, node):
        statement = id(node) in self.statement_calls
        function = node.func
        if isinstance(function, ast.Name):
            if function.id in PY_CALL_NAMES:
                self.add(function.id, "py", node, statement)
            elif function.id == "clock" and self.is_parameter("clock"):
                self.add("clock", "py", node, statement)
            elif function.id == "monotonic" and self.is_parameter("monotonic"):
                self.add("monotonic()", "py", node, statement)
        elif isinstance(function, ast.Attribute):
            dotted = dotted_name(function)
            self.call_functions.add(id(function))
            if dotted in PY_DOTTED_NAMES:
                self.add(dotted, "py", node, statement)
            elif dotted == "self._monotonic":
                self.add("self._monotonic()", "py", node, statement)
        self.generic_visit(node)

    def visit_Attribute(self, node):
        # A plain reference such as a default argument (time.monotonic)
        if id(node) not in self.call_functions:
            dotted = dotted_name(node)
            if dotted in PY_DOTTED_NAMES:
                self.add(dotted, "py", node, False)
        self.generic_visit(node)


def scan_source(text):
    # Returns the list of Occurrence of one source text
    tree = ast.parse(text)
    visitor = TimeVisitor(tree)
    visitor.visit(tree)
    return visitor.found


def group_occurrences(found):
    # function -> token -> list of Occurrence
    grouped = {}
    for item in found:
        by_token = grouped.setdefault(item.function, {})
        by_token.setdefault(item.token, []).append(item)
    return grouped


# SCANNER 3: A TIME READ BEFORE A BLOCKING OPERATION


def own_nodes(function):
    # The nodes of a function body without the bodies of nested functions (the
    # nested definition itself is returned)
    nodes = []
    pending = list(function.body)
    while len(pending) > 0:
        node = pending.pop()
        nodes.append(node)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        for child in ast.iter_child_nodes(node):
            pending.append(child)
    return nodes


def expression_is_clock_call(node, parameter_names):
    # A call that reads a clock
    if not isinstance(node, ast.Call):
        return False
    function = node.func
    if isinstance(function, ast.Name):
        if function.id in CLOCK_SOURCE_NAMES:
            if function.id == "clock":
                return "clock" in parameter_names
            return True
    if isinstance(function, ast.Attribute):
        if dotted_name(function) in CLOCK_SOURCE_DOTTED:
            return True
    return False


def target_names(target):
    names = []
    if isinstance(target, ast.Name):
        names.append(target.id)
    elif isinstance(target, (ast.Tuple, ast.List)):
        for item in target.elts:
            for name in target_names(item):
                names.append(name)
    return names


def function_parameters(function):
    names = set()
    arguments = function.args
    for argument in arguments.posonlyargs + arguments.args + arguments.kwonlyargs:
        names.add(argument.arg)
    return names


def value_is_time(node, tainted, parameters):
    # Does an expression hold a time? A clock call does; a name that holds a
    # time does; the result of a call that converts or derives from a time
    # (to_database_time, get_step_bounds, get_time_step) does when its
    # arguments do. The result of any other call (a lookup that was given a
    # time) is not a time.
    if isinstance(node, ast.Call):
        if expression_is_clock_call(node, parameters):
            return True
        name = ""
        if isinstance(node.func, ast.Name):
            name = node.func.id
        if name in TIME_DERIVING_CALLS:
            for argument in node.args:
                if value_is_time(argument, tainted, parameters):
                    return True
        return False
    if isinstance(node, ast.Name):
        return node.id in tainted
    for child in ast.iter_child_nodes(node):
        if value_is_time(child, tainted, parameters):
            return True
    return False


def tainted_names_of(function):
    # The names of the outer body that hold a time: assigned from a clock call
    # or from another such name, or a parameter named like a time.
    parameters = function_parameters(function)
    tainted = set()
    for name in TIME_PARAMETER_NAMES:
        if name in parameters:
            tainted.add(name)
    nodes = own_nodes(function)
    changed = True
    while changed:
        changed = False
        for node in nodes:
            targets = []
            value = None
            if isinstance(node, ast.Assign):
                value = node.value
                for target in node.targets:
                    for name in target_names(target):
                        targets.append(name)
            elif isinstance(node, ast.AnnAssign):
                value = node.value
                if value is not None:
                    for name in target_names(node.target):
                        targets.append(name)
            elif isinstance(node, ast.AugAssign):
                value = node.value
                for name in target_names(node.target):
                    targets.append(name)
            if value is None:
                continue
            derived = value_is_time(value, tainted, parameters)
            if not derived:
                continue
            for name in targets:
                if name not in tainted:
                    tainted.add(name)
                    changed = True
    return tainted


def local_names_of(function):
    # Parameters and assigned names of a nested function
    names = function_parameters(function)
    for node in ast.walk(function):
        if isinstance(node, ast.Name):
            if isinstance(node.ctx, ast.Store):
                names.add(node.id)
    return names


def find_captures(text):
    # Returns a list of (outer function, nested function, name, line): a name
    # that holds a time in the outer body and is loaded in a nested function
    # that is passed to a call.
    tree = ast.parse(text)
    captures = []
    visitor = QualifiedFunctions()
    visitor.visit(tree)
    for qualified, function in visitor.functions:
        nodes = own_nodes(function)
        nested = {}
        for node in nodes:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                nested[node.name] = node
        if len(nested) == 0:
            continue
        passed = []
        for node in nodes:
            if not isinstance(node, ast.Call):
                continue
            arguments = list(node.args)
            for keyword in node.keywords:
                arguments.append(keyword.value)
            for argument in arguments:
                if isinstance(argument, ast.Name):
                    if argument.id in nested:
                        if argument.id not in passed:
                            passed.append(argument.id)
        if len(passed) == 0:
            continue
        tainted = tainted_names_of(function)
        for name in sorted(passed):
            inner = nested[name]
            local = local_names_of(inner)
            seen = []
            for node in ast.walk(inner):
                if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                    if node.id in tainted and node.id not in local:
                        if node.id not in seen:
                            seen.append(node.id)
                            captures.append((qualified, qualified + "." + name, node.id, node.lineno))
    return captures


class QualifiedFunctions(ast.NodeVisitor):
    def __init__(self):
        self.stack = []
        self.functions = []

    def visit_ClassDef(self, node):
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    def visit_FunctionDef(self, node):
        self.stack.append(node.name)
        self.functions.append((".".join(self.stack), node))
        self.generic_visit(node)
        self.stack.pop()

    def visit_AsyncFunctionDef(self, node):
        self.visit_FunctionDef(node)


# THE CLASSIFICATION TABLE
#
# path -> function -> [(token, count, class, reason)]. A function that has the
# same token twice with two classes lists two entries; the counts add up.
#
# DECISION_DB_FRESH            the deciding statement reads clock_timestamp() once
# DB_READING_RETURNED          the statement returns the database reading to the service
# DECISION_APP_IN_BODY         the injected clock decides, read inside the transaction body
#                              (after the connect, the lock bound and the fences) or
#                              outside any transaction
# GUARD                        value discarded: only proves that the clock works
# FAIL_CLOSED_STALE            a stale reading can only refuse more or cover more
# STAMP                        a creation or issue time that is written, not judged
# CLEANUP                      the retention cut of a deletion
# RATE_WINDOW                  the window of a rate limit or a quota
# BUDGET_MONOTONIC             the monotonic clock of a time budget or a response floor
# PRE_READ_NOT_AUTHORITATIVE   an early read; the decision is made again later
# PASS_THROUGH                 the clock source itself, or a conversion of a time
# BUSINESS                     a business date, no authentication decision
# OPEN_FINDING                 (extra) a stale pre-transaction time that decides an
#                              acceptance: reported, not accepted (see OPEN_FINDINGS)

EXTRA_CLASSES = ("OPEN_FINDING",)

REPO = "carelog/database/repositories/"
SEC = "carelog/security/"
SVC = "carelog/services/"

R_FRESH = "R2B: one fresh clock_timestamp() reading in the deciding statement"
R_GUARD = "a broken injected clock refuses before any work; the value is discarded"
R_STAMP_DB = "the database clock writes the time of the change; it is stored, not judged"
R_CAP_STALE = (
    "counts open or unexpired rows with the transaction clock, which is never "
    "later than the clock of a later check, so a stale reading counts more rows "
    "(a stricter cap)"
)
R_REVOKE_STALE = (
    "only skips rows that are expired at the start of the transaction; a later "
    "validation reads the database clock, which is never earlier, so a skipped "
    "row is refused anyway"
)

TIME_USES = {
    "carelog/config/operation_budget.py": {
        "OperationBudget.__init__": [
            ("time.monotonic", 1, "BUDGET_MONOTONIC", "default monotonic clock of a budget"),
            ("monotonic()", 1, "BUDGET_MONOTONIC", "the deadline of a budget on the monotonic clock"),
        ],
        "OperationBudget.remaining_ms": [
            ("self._monotonic()", 1, "BUDGET_MONOTONIC", "remaining time of a budget"),
        ],
    },
    "carelog/database/workload_credentials.py": {
        "utc_now": [
            ("datetime.now", 1, "PASS_THROUGH", "clock source for the expiry check of a workload credential; no session or MFA decision"),
        ],
    },
    REPO + "archive_client.py": {
        "archive_client_record": [
            ("current_timestamp", 1, "STAMP", "archived_at " + R_STAMP_DB),
            ("current_timestamp", 1, "STAMP", "updated_at " + R_STAMP_DB),
        ],
    },
    # F15-F24 (Aurora DSQL has no trigger): the business UPDATE statements
    # set updated_at from the database clock. No decision reads it.
    REPO + "cancel_visit.py": {
        "cancel_visit_record": [("current_timestamp", 1, "STAMP", "updated_at " + R_STAMP_DB)],
    },
    REPO + "complete_visit.py": {
        "complete_visit_record": [("current_timestamp", 1, "STAMP", "updated_at " + R_STAMP_DB)],
    },
    REPO + "update_client.py": {
        "update_client_record": [("current_timestamp", 1, "STAMP", "updated_at " + R_STAMP_DB)],
    },
    REPO + "update_expense.py": {
        "update_expense_record": [("current_timestamp", 1, "STAMP", "updated_at " + R_STAMP_DB)],
    },
    # RECEIPT-02: one module constant of the database clock, written into
    # updated_at, deleted_at and stored_at of receipt rows. No decision reads it.
    REPO + "receipts.py": {
        "<module>": [("current_timestamp", 1, "STAMP", "updated_at, deleted_at, stored_at " + R_STAMP_DB)],
    },
    REPO + "update_service.py": {
        "update_service_record": [("current_timestamp", 1, "STAMP", "updated_at " + R_STAMP_DB)],
    },
    REPO + "update_trip.py": {
        "update_trip_record": [("current_timestamp", 1, "STAMP", "updated_at " + R_STAMP_DB)],
    },
    REPO + "update_visit.py": {
        "update_visit_record": [("current_timestamp", 1, "STAMP", "updated_at " + R_STAMP_DB)],
    },
    REPO + "update_visit_distance.py": {
        "update_visit_distance": [("current_timestamp", 1, "STAMP", "updated_at " + R_STAMP_DB)],
    },
    REPO + "update_visit_worker.py": {
        "update_visit_worker_record": [("current_timestamp", 1, "STAMP", "updated_at " + R_STAMP_DB)],
    },
    REPO + "set_alias_client_archived.py": {
        "set_alias_client_archived": [("current_timestamp", 1, "STAMP", "archived_at " + R_STAMP_DB)],
    },
    REPO + "consume_one_time_token.py": {
        "consume_one_time_token": [("clock_timestamp", 1, "DECISION_DB_FRESH", R_FRESH)],
    },
    REPO + "consume_password_reset.py": {
        "consume_password_reset": [("clock_timestamp", 1, "DECISION_DB_FRESH", R_FRESH)],
    },
    REPO + "consume_step_up_proof.py": {
        "consume_step_up_proof": [("clock_timestamp", 1, "DECISION_DB_FRESH", R_FRESH)],
    },
    REPO + "count_open_bootstrap_invitations_of_email.py": {
        "count_open_bootstrap_invitations_of_email": [("current_timestamp", 2, "FAIL_CLOSED_STALE", R_CAP_STALE)],
    },
    REPO + "count_open_standalone_invitations_of_email.py": {
        "count_open_standalone_invitations_of_email": [("current_timestamp", 2, "FAIL_CLOSED_STALE", R_CAP_STALE)],
    },
    REPO + "insert_standalone_invitation.py": {
        "insert_standalone_invitation": [("current_timestamp", 1, "STAMP", "expiry of a new invitation " + R_STAMP_DB)],
    },
    REPO + "select_bootstrap_invitation.py": {
        "select_bootstrap_invitation": [("clock_timestamp", 1, "DECISION_DB_FRESH", R_FRESH)],
    },
    REPO + "select_standalone_invitation.py": {
        "select_standalone_invitation": [("clock_timestamp", 1, "DECISION_DB_FRESH", R_FRESH)],
    },
    REPO + "count_open_bootstrap_invitations.py": {
        "count_open_bootstrap_invitations": [("current_timestamp", 2, "FAIL_CLOSED_STALE", "open invitations for a cap: " + R_CAP_STALE)],
    },
    REPO + "count_open_member_invitations.py": {
        "count_open_member_invitations": [("current_timestamp", 1, "FAIL_CLOSED_STALE", "open invitations for a cap: " + R_CAP_STALE)],
    },
    REPO + "count_recent_provisioning_requests.py": {
        "count_recent_provisioning_requests": [("current_timestamp", 1, "RATE_WINDOW", "quota window of provisioning requests, measured on the database clock")],
    },
    # F34: the operator writes users.updated_at in the deactivation and the
    # reactivation (Aurora DSQL has no trigger). Only a stamp: no runtime
    # role, the application or the definer role may even SELECT
    # users.updated_at, and no repository, service or definer function reads it.
    REPO + "deactivate_account.py": {
        "deactivate_account": [("current_timestamp", 1, "STAMP", "users.updated_at " + R_STAMP_DB)],
    },
    REPO + "reactivate_account.py": {
        "reactivate_account": [("current_timestamp", 1, "STAMP", "users.updated_at " + R_STAMP_DB)],
    },
    REPO + "delete_expired_auth_records.py": {
        # F36: the third use selects the step-up proofs of expired sessions,
        # which are removed before their session (same expiry cut).
        "delete_expired_auth_records": [("current_timestamp", 3, "CLEANUP", "retention cut of the cleanup of expired sessions, their step-up proofs and one-time tokens")],
    },
    REPO + "insert_authenticated_session.py": {
        "insert_authenticated_session": [("current_timestamp", 1, "FAIL_CLOSED_STALE", "unexpired sessions for the soft session cap: " + R_CAP_STALE)],
    },
    REPO + "insert_bootstrap_invitation.py": {
        "insert_bootstrap_invitation": [("current_timestamp", 1, "STAMP", "expiry of a new invitation " + R_STAMP_DB)],
    },
    REPO + "insert_member_invitation.py": {
        "insert_member_invitation": [("current_timestamp", 1, "STAMP", "expiry of a new invitation " + R_STAMP_DB)],
    },
    REPO + "insert_password_reset.py": {
        "insert_password_reset": [
            ("current_timestamp", 1, "STAMP", "expiry of a new reset (transaction clock, so never later than the real lifetime)"),
            ("current_timestamp", 1, "FAIL_CLOSED_STALE", "open resets for the cap: " + R_CAP_STALE),
        ],
    },
    REPO + "insert_step_up_proof.py": {
        "insert_step_up_proof": [("clock_timestamp", 1, "DECISION_DB_FRESH", R_FRESH)],
    },
    REPO + "lock_organization.py": {
        "lock_organization": [("current_timestamp", 1, "STAMP", "updated_at " + R_STAMP_DB)],
    },
    REPO + "revoke_all_open_invitations.py": {
        "revoke_all_open_invitations": [("current_timestamp", 1, "FAIL_CLOSED_STALE", "revokes open invitations only: " + R_CAP_STALE)],
    },
    REPO + "revoke_open_invitations_of_email.py": {
        "revoke_open_invitations_of_email": [("current_timestamp", 1, "FAIL_CLOSED_STALE", "revokes open invitations only: " + R_CAP_STALE)],
    },
    REPO + "revoke_user_sessions.py": {
        "revoke_user_sessions": [("current_timestamp", 1, "FAIL_CLOSED_STALE", "logout-all markers (SQL kept unchanged by R2C): " + R_REVOKE_STALE)],
    },
    REPO + "select_account_activation.py": {
        "select_account_activation": [("clock_timestamp", 1, "DECISION_DB_FRESH", R_FRESH)],
    },
    REPO + "select_authorization_state.py": {
        "select_authorization_state": [("clock_timestamp", 1, "DECISION_DB_FRESH", R_FRESH)],
    },
    REPO + "select_invitation_by_digest.py": {
        "select_invitation_by_digest": [("current_timestamp", 1, "PRE_READ_NOT_AUTHORITATIVE", "inspection of an invitation; the redemption is decided in the definer function")],
    },
    REPO + "select_lifecycle_cutoff.py": {
        "select_lifecycle_cutoff": [("current_timestamp", 1, "CLEANUP", "retention cut taken from the database clock, never the clock of the job machine")],
    },
    REPO + "select_member_invitation.py": {
        "select_member_invitation": [("current_timestamp", 1, "BUSINESS", "status shown for an invitation (expired or open); no acceptance")],
    },
    REPO + "select_organization_invitations.py": {
        "select_organization_invitations": [("current_timestamp", 1, "BUSINESS", "status shown in the invitation list; no acceptance")],
    },
    REPO + "select_password_reset.py": {
        "select_password_reset": [("clock_timestamp", 1, "DECISION_DB_FRESH", R_FRESH)],
    },
    REPO + "select_platform_authorization.py": {
        "select_platform_authorization": [("clock_timestamp", 1, "DECISION_DB_FRESH", R_FRESH)],
    },
    REPO + "select_session_is_current.py": {
        "select_session_is_current": [("clock_timestamp", 1, "DECISION_DB_FRESH", R_FRESH)],
    },
    REPO + "select_session_state.py": {
        "select_session_state": [("clock_timestamp", 1, "DB_READING_RETURNED", "R2C Fix B: one inline reading returned as database_now; validate_session judges expiry on it")],
    },
    REPO + "supersede_open_invitations.py": {
        "supersede_open_invitations": [("current_timestamp", 1, "FAIL_CLOSED_STALE", "supersedes open invitations only: " + R_CAP_STALE)],
    },
    REPO + "update_membership.py": {
        "update_membership": [("current_timestamp", 1, "STAMP", "updated_at " + R_STAMP_DB)],
    },
    REPO + "update_organization_active.py": {
        "update_organization_active": [("current_timestamp", 1, "STAMP", "updated_at " + R_STAMP_DB)],
    },
    REPO + "update_password_credential.py": {
        "update_password_credential": [("current_timestamp", 1, "STAMP", "changed_at " + R_STAMP_DB)],
    },
    REPO + "validate_step_up_proof.py": {
        "validate_step_up_proof": [("clock_timestamp", 1, "DECISION_DB_FRESH", R_FRESH)],
    },
    SEC + "account_activation.py": {
        "inspect_invitation": [("read_clock", 1, "GUARD", R_GUARD)],
        "redeem_invitation": [("read_clock", 1, "GUARD", R_GUARD)],
        "begin_activation_enrollment": [("read_clock", 1, "GUARD", R_GUARD)],
        "complete_activation": [("read_clock", 1, "GUARD", R_GUARD)],
        "accept_invitation": [("read_clock", 1, "GUARD", R_GUARD)],
        "_complete": [("read_clock", 1, "PRE_READ_NOT_AUTHORITATIVE", "reading for the code match of the verifier (R03B); complete_verified_activation bounds the step again on its fresh clock_timestamp()")],
    },
    SEC + "disaster_recovery.py": {
        "run_recovery": [("read_clock", 1, "STAMP", "time of a recovery checkpoint written by the operator command")],
    },
    SEC + "identity.py": {
        "ExternalIdentityAdapter.resolve": [("read_clock", 1, "DECISION_APP_IN_BODY", "age of an external assertion against the injected clock; no database transaction")],
    },
    SEC + "kms_key_provider.py": {
        "KmsKeyProvider.__init__": [("time.monotonic", 1, "BUDGET_MONOTONIC", "default monotonic clock of the KMS call limits")],
        "KmsMaintenanceKeyProvider.__init__": [("time.monotonic", 1, "BUDGET_MONOTONIC", "default monotonic clock of the KMS call limits")],
    },
    SEC + "lifecycle_api.py": {
        "LifecycleApi.complete_recovery": [("read_clock", 1, "PRE_READ_NOT_AUTHORITATIVE", "reads the owner of the proof for the notice; the service decides again")],
    },
    SEC + "lifecycle_support.py": {
        "approved_documents": [
            ("read_clock", 1, "PRE_READ_NOT_AUTHORITATIVE", "release metadata preflight, checked again against the owner policy on the fresh database clock after locking"),
        ],
        "verify_active_totp": [
            ("read_clock", 1, "PRE_READ_NOT_AUTHORITATIVE", "finds the step of the code; the recording statement re-checks the window with the in-body clock"),
            ("find_matching_step", 1, "PRE_READ_NOT_AUTHORITATIVE", "finds the step of the code; the recording statement re-checks the window with the in-body clock"),
        ],
        "wait_for_response_floor": [
            ("time.monotonic", 1, "BUDGET_MONOTONIC", "default monotonic clock of the response floor"),
            ("monotonic()", 1, "BUDGET_MONOTONIC", "elapsed time of the response floor"),
        ],
    },
    SEC + "mfa_challenge_lookup.py": {
        "find_challenge_result": [
            ("read_clock", 1, "PRE_READ_NOT_AUTHORITATIVE", "early look at an open challenge; the consumption in the issuing transaction decides"),
            ("to_database_time", 1, "PRE_READ_NOT_AUTHORITATIVE", "early look at an open challenge; the consumption in the issuing transaction decides"),
        ],
    },
    SEC + "mfa_enrollment.py": {
        "begin_first_enrollment": [("read_clock", 1, "GUARD", R_GUARD)],
        "begin_recovery_enrollment": [("read_clock", 1, "GUARD", R_GUARD)],
        "begin_replacement_with_step_up": [("read_clock", 1, "GUARD", R_GUARD)],
        "confirm_enrollment": [("read_clock", 1, "GUARD", R_GUARD)],
        "confirm_replacement_with_step_up": [("read_clock", 1, "GUARD", R_GUARD)],
        "revoke_authenticator": [("read_clock", 1, "GUARD", R_GUARD)],
        "_create_pending": [("read_clock", 1, "STAMP", "creation and expiry stamp of a pending authenticator; a stale reading only shortens it")],
        "_store_pending.work": [("to_database_time", 2, "STAMP", "stamps of a pending authenticator (see OPEN_CAPTURES); a stale reading only shortens it")],
        "check_pending_code": [
            ("read_clock", 1, "PRE_READ_NOT_AUTHORITATIVE", "early check of the pending code; _confirm.work decides with the in-body clock"),
        ],
        "match_pending_seed": [
            ("find_matching_step", 1, "PRE_READ_NOT_AUTHORITATIVE", "code match at the reading of the caller: check_pending_code (_confirm.work decides with the in-body clock) and account_activation._complete (the definer bounds the step on its fresh clock)"),
        ],
        "check_pending_code.read_work": [("to_database_time", 1, "PRE_READ_NOT_AUTHORITATIVE", "early read of the pending seed; _confirm.work decides with the in-body clock")],
        "_confirm": [("read_clock", 1, "GUARD", R_GUARD)],
        "_confirm.work": [
            ("read_clock", 1, "DECISION_APP_IN_BODY", "read after the fences, per attempt (R2B)"),
            ("get_step_bounds", 1, "DECISION_APP_IN_BODY", "step bounds from the in-body reading"),
            ("to_database_time", 1, "DECISION_APP_IN_BODY", "enrollment time from the in-body reading"),
        ],
        "_get_fresh_session_user": [("read_clock", 1, "DECISION_APP_IN_BODY", "freshness window of a session that validate_session already judged on the database clock")],
    },
    SEC + "mfa_recovery.py": {
        "generate_recovery_codes": [("read_clock", 1, "GUARD", R_GUARD)],
        "regenerate_recovery_codes": [("read_clock", 1, "GUARD", R_GUARD)],
        "begin_recovery_enrollment_with_proof": [("read_clock", 1, "PRE_READ_NOT_AUTHORITATIVE", "validates the proof for its owner only; the consumption in _complete_recovery.work decides")],
        "complete_recovery_enrollment": [("read_clock", 1, "PRE_READ_NOT_AUTHORITATIVE", "validates the proof for its owner only; the consumption in _complete_recovery.work decides")],
        "redeem_recovery_code": [("read_clock", 1, "GUARD", R_GUARD)],
        "consume_recovery_proof_once": [("read_clock", 1, "GUARD", R_GUARD)],
        "consume_recovery_proof_once.work": [
            ("read_clock", 1, "DECISION_APP_IN_BODY", "R2C F5: read after the lock bound, per attempt; judges the proof expiry and age"),
            ("to_database_time", 1, "DECISION_APP_IN_BODY", "R2C F5: proof check time from the in-body reading"),
        ],
        "_redeem": [("read_clock", 1, "GUARD", R_GUARD)],
        "_redeem.work": [
            ("read_clock", 1, "DECISION_APP_IN_BODY", "R2C F4: read after the lock bound, per attempt; judges the challenge consumption"),
            ("to_database_time", 1, "DECISION_APP_IN_BODY", "R2C F4: database_now of the challenge consumption and the proof issue time, from the in-body reading"),
            ("to_database_time", 1, "STAMP", "expiry stamp of the new recovery proof, from the in-body reading (a stored value, not judged)"),
        ],
        "_read_proof_user": [("to_database_time", 1, "PRE_READ_NOT_AUTHORITATIVE", "read only: tells the service the owner of the proof; the consumption decides")],
        "_complete_recovery": [("read_clock", 1, "GUARD", R_GUARD)],
        "_complete_recovery.work": [
            ("read_clock", 1, "DECISION_APP_IN_BODY", "read after the guard and the fences, per attempt (R2B)"),
            ("to_database_time", 1, "DECISION_APP_IN_BODY", "proof time from the in-body reading"),
            ("get_step_bounds", 1, "DECISION_APP_IN_BODY", "step bounds from the in-body reading"),
        ],
    },
    SEC + "mfa_service.py": {
        "start_mfa_challenge": [("read_clock", 1, "STAMP", "issue and expiry stamp of a challenge; a stale reading only shortens it")],
        "start_mfa_challenge.work": [("to_database_time", 2, "STAMP", "issue and expiry stamp of a challenge (see OPEN_CAPTURES)")],
        "complete_mfa_login": [("read_clock", 1, "GUARD", R_GUARD)],
        "purge_expired_mfa_records": [
            ("read_clock", 1, "CLEANUP", "retention cut of the purge"),
            ("to_database_time", 1, "CLEANUP", "retention cut of the purge"),
        ],
        "_verify_and_issue": [
            ("read_clock", 1, "PRE_READ_NOT_AUTHORITATIVE", "finds the TOTP step and stamps the evidence; issue_session re-checks challenge and step in its body"),
            ("find_matching_step", 1, "PRE_READ_NOT_AUTHORITATIVE", "finds the TOTP step; issue_session re-checks the window in its body"),
        ],
    },
    SEC + "password_change.py": {
        "change_password": [("read_clock", 1, "GUARD", R_GUARD)],
    },
    SEC + "password_reset.py": {
        "request_password_reset": [
            ("time.monotonic", 1, "BUDGET_MONOTONIC", "default monotonic clock of the response floor"),
            ("read_clock", 1, "GUARD", R_GUARD),
            ("monotonic()", 1, "BUDGET_MONOTONIC", "start of the response floor"),
        ],
        "complete_password_reset": [("read_clock", 1, "GUARD", R_GUARD)],
        "_deliver": [("read_clock", 1, "BUSINESS", "expiry time named in the notice of the reset")],
        "_complete": [("read_clock", 1, "GUARD", R_GUARD)],
        "_complete.work": [
            ("get_step_bounds", 1, "DECISION_APP_IN_BODY", "read after the fences, per attempt (R2B)"),
            ("read_clock", 1, "DECISION_APP_IN_BODY", "read after the fences, per attempt (R2B)"),
        ],
    },
    SEC + "postgres_rate_limit_store.py": {
        "PostgresRateLimitStore._reserve_in_transaction": [("to_database_time", 3, "RATE_WINDOW", "window ends and lease times of the rate limiter, from the limiter request")],
        "PostgresRateLimitStore._reserve_counters_in_transaction": [("to_database_time", 1, "RATE_WINDOW", "window ends of the counters-only receipt limits (R7), from the limiter request")],
        "PostgresRateLimitMaintenance.purge_expired": [
            ("read_clock", 1, "CLEANUP", "retention cut of the purge"),
            ("to_database_time", 1, "CLEANUP", "retention cut of the purge"),
        ],
    },
    SEC + "rate_limiter.py": {
        "DistributedRateLimiter._read_now": [("read_clock", 1, "RATE_WINDOW", "clock of the rate limit windows")],
    },
    SEC + "session_policy.py": {
        "system_clock": [("datetime.now", 1, "PASS_THROUGH", "the default application clock")],
        "read_clock": [("clock", 1, "PASS_THROUGH", "validates and returns the injected clock")],
    },
    SEC + "session_service.py": {
        "issue_session": [("read_clock", 1, "PRE_READ_NOT_AUTHORITATIVE", "outer time for the early refusal checks only; the attempt reads its own time inside work")],
        "issue_session.work": [
            ("read_clock", 1, "DECISION_APP_IN_BODY", "R2C: attempt_now after the lock bound, per attempt"),
            ("get_step_bounds", 1, "DECISION_APP_IN_BODY", "R2C: step bounds from attempt_now"),
            ("to_database_time", 2, "DECISION_APP_IN_BODY", "R2C: challenge consumption time and new session expiry from attempt_now"),
        ],
        "validate_session": [
            ("read_clock", 1, "GUARD", R_GUARD),
            ("read_clock", 1, "DECISION_APP_IN_BODY", "R2C Fix B: extra refuse-only guard after the state read; the database reading decides"),
        ],
        "revoke_session": [("read_clock", 1, "GUARD", R_GUARD)],
    },
    SEC + "step_up.py": {
        "issue_step_up_proof": [("read_clock", 1, "GUARD", R_GUARD)],
        "issue_step_up_proof.work": [
            ("get_step_bounds", 1, "DECISION_APP_IN_BODY", "R2C: step bounds read after the lock bound, per attempt"),
            ("read_clock", 1, "DECISION_APP_IN_BODY", "R2C: clock read after the lock bound, per attempt"),
        ],
    },
    SEC + "totp.py": {
        "find_matching_step": [("get_time_step", 1, "PASS_THROUGH", "derives the step from the time that the caller gives")],
        "get_step_bounds": [("get_time_step", 1, "PASS_THROUGH", "derives the step from the time that the caller gives")],
    },
    SVC + "authorization.py": {
        "context_has_expired": [("_now", 1, "DECISION_APP_IN_BODY", "context expiry judged by the caller after its fences")],
        "_session_is_current": [("_now", 1, "DECISION_APP_IN_BODY", "context expiry judged after the fences, next to the database state of the same statement")],
        "_now": [("datetime.now", 1, "PASS_THROUGH", "the application clock of the authorization")],
    },
    SVC + "receipts.py": {
        "sweep_receipt_files": [("datetime.now", 1, "CLEANUP", "age cut of the sweep of unfinished receipt uploads; no access or session decision")],
        "sweep_orphan_objects": [("datetime.now", 1, "CLEANUP", "age cut of the sweep of receipt objects without a row; no access or session decision")],
    },
    SVC + "expenses.py": {
        "validate_expense_date": [("datetime.now", 1, "BUSINESS", "business date check")],
    },
    SVC + "planning.py": {
        "get_overdue_planned_visits": [("datetime.now", 1, "BUSINESS", "business reference date")],
    },
    SVC + "report_engine.py": {
        "get_current_time": [("datetime.now", 1, "BUSINESS", "reference day of a report period; the data source authorizes the access separately")],
    },
    SVC + "visits.py": {
        "validate_completed_times": [("datetime.now", 2, "BUSINESS", "business time checks of a visit")],
        # N1: the default day is chosen inside the unit of work, so every
        # attempt reads the clock again.
        "complete_visit.work": [("datetime.now", 1, "BUSINESS", "default completion date")],
        "_search_dates": [("datetime.now", 1, "BUSINESS", "default month of a visit search; the access is authorized separately")],
    },
}

# The captured pre-transaction times that are allowed, each with a reason:
# path -> [(outer function, nested function, name, class, reason)]. issue_session
# and issue_step_up_proof must have none (FORBIDDEN_CAPTURE_FUNCTIONS).
ALLOWED_CAPTURES = {
    SEC + "mfa_enrollment.py": [
        ("_store_pending", "_store_pending.work", "now", "STAMP",
         "stamps created_at and the enrollment expiry of a pending authenticator; a stale time only shortens it"),
        ("check_pending_code", "check_pending_code.read_work", "now", "PRE_READ_NOT_AUTHORITATIVE",
         "read-only early look; _confirm.work reads its own clock and decides"),
    ],
    SEC + "mfa_recovery.py": [
        ("_read_proof_user", "_read_proof_user.work", "database_now", "PRE_READ_NOT_AUTHORITATIVE",
         "read-only: tells the service the owner of the proof; the consumption decides"),
    ],
    SEC + "mfa_service.py": [
        ("start_mfa_challenge", "start_mfa_challenge.work", "now", "STAMP",
         "issue time of a challenge; a stale time only shortens it"),
        ("start_mfa_challenge", "start_mfa_challenge.work", "expires_at", "STAMP",
         "expiry of a challenge; a stale time only shortens it"),
        ("purge_expired_mfa_records", "purge_expired_mfa_records.work", "cutoff", "CLEANUP",
         "retention cut of a deletion"),
    ],
    SEC + "postgres_rate_limit_store.py": [
        ("PostgresRateLimitMaintenance.purge_expired", "PostgresRateLimitMaintenance.purge_expired.work", "cutoff", "CLEANUP",
         "retention cut of a deletion"),
    ],
}
FORBIDDEN_CAPTURE_FUNCTIONS = {
    SEC + "session_service.py": ("issue_session",),
    SEC + "step_up.py": ("issue_step_up_proof",),
    SEC + "mfa_recovery.py": (
        "_redeem",
        "consume_recovery_proof_once",
        "_complete_recovery",
    ),
}
CAPTURE_CLASSES = ("STAMP", "CLEANUP", "PRE_READ_NOT_AUTHORITATIVE", "OPEN_FINDING")

# The open findings of this tripwire: stale pre-transaction times that decide
# an acceptance, as (path, function, label). None is open now (R2C-F4 and
# R2C-F5 were fixed). The class OPEN_FINDING stays available: a future finding
# is recorded here and in TIME_USES, and the test below fails when one is fixed
# (its entries must then be removed) or when an unrecorded one appears.
OPEN_FINDINGS = ()

# Files that must contain no SQL time token at all
TIME_FREE = (
    REPO + "revoke_session_by_digest.py",
    REPO + "revoke_session.py",
    REPO + "bump_session_account_fence.py",
    REPO + "bump_session_user_fences.py",
    REPO + "insert_active_totp_step.py",
)

# The repositories that must read ONLY clock_timestamp: the R2B fixed ones
# (their counts come from the R2B tripwire) plus the session state read.
SESSION_STATE_REPOSITORY = "select_session_state.py"

MUST_COVER = (
    SEC + "session_service.py",
    SEC + "step_up.py",
    SEC + "mfa_service.py",
    SEC + "mfa_enrollment.py",
    SEC + "mfa_recovery.py",
    SEC + "password_reset.py",
    SEC + "password_change.py",
    SEC + "account_activation.py",
    SEC + "lifecycle_support.py",
    SVC + "authorization.py",
    REPO + "consume_step_up_proof.py",
    REPO + "insert_step_up_proof.py",
    REPO + "validate_step_up_proof.py",
    REPO + "select_session_state.py",
    REPO + "select_session_is_current.py",
    REPO + "consume_password_reset.py",
    REPO + "select_password_reset.py",
    REPO + "consume_one_time_token.py",
    REPO + "revoke_session_by_digest.py",
    REPO + "select_authorization_state.py",
)


# THE CHECKS (pure functions, so the controls can feed synthetic input)


def scan_tree(root):
    # path -> list of Occurrence for every file of the scope
    scanned = {}
    for relative in list_scope(root):
        text = (root / relative).read_text(encoding="utf-8")
        scanned[relative] = scan_source(text)
    return scanned


def check_time_uses(scanned, table):
    problems = []
    for path in sorted(set(list(scanned.keys()) + list(table.keys()))):
        if path not in scanned:
            problems.append(path + ": entry for a file that is not in scope or does not exist")
            continue
        grouped = group_occurrences(scanned[path])
        if len(grouped) > 0 and path not in table:
            problems.append(path + ": file in scope with time uses but no entry")
            continue
        entries = table.get(path, {})
        functions = sorted(set(list(grouped.keys()) + list(entries.keys())))
        for function in functions:
            listed = entries.get(function, [])
            found_by_token = grouped.get(function, {})
            tokens = set(found_by_token.keys())
            for entry in listed:
                tokens.add(entry[0])
            for token in sorted(tokens):
                where = path + " " + function + " " + token
                found = found_by_token.get(token, [])
                mine = []
                for entry in listed:
                    if entry[0] == token:
                        mine.append(entry)
                if len(found) > 0 and len(mine) == 0:
                    problems.append(where + ": unclassified occurrence")
                    continue
                if len(found) == 0 and len(mine) > 0:
                    problems.append(where + ": stale table entry without an occurrence")
                    continue
                total = 0
                guards = 0
                for entry in mine:
                    problems.extend(check_entry(where, entry))
                    if type(entry[1]) is int:
                        total = total + entry[1]
                        if entry[2] == "GUARD":
                            guards = guards + entry[1]
                if total != len(found):
                    problems.append(where + ": count " + str(total) + " in the table, " + str(len(found)) + " found")
                statements = 0
                for item in found:
                    if item.statement:
                        statements = statements + 1
                if guards > statements:
                    problems.append(where + ": GUARD is only for a call whose value is discarded")
    return problems


def check_entry(where, entry):
    problems = []
    if type(entry) is not tuple or len(entry) != 4:
        return [where + ": an entry is (token, count, class, reason)"]
    token, count, class_name, reason = entry
    if type(count) is not int or count < 1:
        problems.append(where + ": the count must be a positive integer")
    if class_name not in CLASSES and class_name not in EXTRA_CLASSES:
        problems.append(where + ": unknown class " + str(class_name))
    if type(reason) is not str or len(reason.strip()) == 0:
        problems.append(where + ": empty reason")
    if class_name == "BUDGET_MONOTONIC" and token not in MONOTONIC_TOKENS:
        problems.append(where + ": BUDGET_MONOTONIC is only for the monotonic clock")
    return problems


def check_captures(found, allowed, forbidden):
    # found: path -> [(outer, nested, name, line)]
    # allowed: path -> [(outer, nested, name, class, reason)]
    # forbidden: path -> (outer function names that may have no capture)
    problems = []
    for path in sorted(set(list(found.keys()) + list(allowed.keys()))):
        listed = allowed.get(path, [])
        seen = []
        for outer, nested, name, line in found.get(path, []):
            seen.append((outer, nested, name))
            for blocked in forbidden.get(path, ()):
                if outer == blocked or outer.startswith(blocked + "."):
                    problems.append(path + " " + outer + ": captured pre-transaction time " + name + " in a function that must have none")
            known = False
            for entry in listed:
                if entry[0] == outer and entry[1] == nested and entry[2] == name:
                    known = True
            if not known:
                problems.append(path + " " + nested + ": unlisted captured pre-transaction time " + name)
        for entry in listed:
            where = path + " " + entry[1] + " " + entry[2]
            if (entry[0], entry[1], entry[2]) not in seen:
                problems.append(where + ": stale capture entry")
            if entry[3] not in CAPTURE_CLASSES:
                problems.append(where + ": unknown capture class")
            if len(entry[4].strip()) == 0:
                problems.append(where + ": empty reason")
    return problems


def sql_tokens_of(text):
    # The SQL time tokens of a source text, in order
    tokens = []
    for item in scan_source(text):
        if item.kind == "sql":
            tokens.append(item.token)
    return tokens


def time_free_problems(texts):
    # texts: path -> source text
    problems = []
    for path in sorted(texts.keys()):
        tokens = sql_tokens_of(texts[path])
        if len(tokens) > 0:
            problems.append(path + ": SQL time token " + ",".join(tokens) + " in a time-free file")
    return problems


def only_clock_timestamp_problems(texts, expected_counts):
    # texts: path -> source text; expected_counts: path -> number of
    # clock_timestamp readings. Nothing else may appear.
    problems = []
    for path in sorted(texts.keys()):
        counts = {}
        for token in sql_tokens_of(texts[path]):
            counts[token] = counts.get(token, 0) + 1
        for token in sorted(counts.keys()):
            if token != "clock_timestamp":
                problems.append(path + ": forbidden SQL time token " + token)
        if counts.get("clock_timestamp", 0) != expected_counts[path]:
            problems.append(path + ": the number of clock_timestamp readings changed")
    return problems


def capture_report(root):
    found = {}
    for relative in list_scope(root):
        text = (root / relative).read_text(encoding="utf-8")
        items = find_captures(text)
        if len(items) > 0:
            found[relative] = items
    return found


# TESTS ON THE REAL TREE


def test_the_scanned_module_set_is_not_empty_and_contains_the_security_modules():
    # Coverage preservation: the directory listings are not empty and the
    # modules that decide sessions, MFA, step-up and the lifecycle are in them.
    found = list_scope(ROOT)
    assert len(found) > 100
    for directory in SCOPE_DIRECTORIES:
        count = 0
        for path in found:
            if path.startswith(directory + "/"):
                count = count + 1
        assert count > 0, directory
    for path in MUST_COVER:
        assert path in found, path
    for path in SCOPE_FILES:
        if (ROOT / path).is_file():
            assert path in found, path


def test_every_time_use_of_the_tree_is_classified_exactly():
    problems = check_time_uses(scan_tree(ROOT), TIME_USES)

    assert problems == []


def test_every_captured_pre_transaction_time_is_listed_and_issue_functions_have_none():
    problems = check_captures(
        capture_report(ROOT), ALLOWED_CAPTURES, FORBIDDEN_CAPTURE_FUNCTIONS
    )

    assert problems == []


# The retried bodies whose time is read inside them (R2C): path, the body,
# the classes that its entries may have, and the outer function with the
# classes that its entries may have (the early reads of the outer function
# decide nothing).
IN_BODY_DECISIONS = (
    (SEC + "session_service.py", "issue_session.work", ("DECISION_APP_IN_BODY",),
     "issue_session", ("PRE_READ_NOT_AUTHORITATIVE",)),
    (SEC + "step_up.py", "issue_step_up_proof.work", ("DECISION_APP_IN_BODY",),
     "issue_step_up_proof", ("GUARD",)),
    (SEC + "mfa_recovery.py", "_redeem.work", ("DECISION_APP_IN_BODY", "STAMP"),
     "_redeem", ("GUARD",)),
    (SEC + "mfa_recovery.py", "consume_recovery_proof_once.work", ("DECISION_APP_IN_BODY",),
     "consume_recovery_proof_once", ("GUARD",)),
    (SEC + "mfa_recovery.py", "_complete_recovery.work", ("DECISION_APP_IN_BODY",),
     "_complete_recovery", ("GUARD",)),
)


def test_the_retried_bodies_of_r2c_hold_no_stale_time_for_a_decision():
    # R2C: every time of an acceptance decision of these functions (the session
    # issue, the step-up issue, the recovery redemption, the recovery proof
    # consumption and the recovery completion) is read inside the retried
    # body. The table has no decision pre-read and no capture for them.
    captures = capture_report(ROOT)
    for path in sorted(FORBIDDEN_CAPTURE_FUNCTIONS.keys()):
        for outer, nested, name, line in captures.get(path, []):
            for blocked in FORBIDDEN_CAPTURE_FUNCTIONS[path]:
                assert not outer.startswith(blocked), (path, outer, name)
    covered = []
    for path, body, body_classes, outer, outer_classes in IN_BODY_DECISIONS:
        covered.append((path, outer))
        assert outer in FORBIDDEN_CAPTURE_FUNCTIONS[path], (path, outer)
        assert len(TIME_USES[path][body]) > 0, (path, body)
        for token, count, class_name, reason in TIME_USES[path][body]:
            assert class_name in body_classes, (path, body, token)
        for token, count, class_name, reason in TIME_USES[path][outer]:
            assert class_name in outer_classes, (path, outer, token)
    assert len(covered) == 5


def test_the_time_free_files_contain_no_sql_time_token():
    texts = {}
    for path in TIME_FREE:
        if (ROOT / path).is_file():
            texts[path] = (ROOT / path).read_text(encoding="utf-8")
    # The files that must exist for this test to mean something
    assert REPO + "revoke_session_by_digest.py" in texts
    assert REPO + "insert_active_totp_step.py" in texts

    assert time_free_problems(texts) == []


def test_the_fixed_repositories_and_the_session_state_read_use_only_clock_timestamp():
    from tests.test_auth_fresh_clock_attacks import FIXED_REPOSITORIES

    texts = {}
    expected = {}
    for name in sorted(FIXED_REPOSITORIES.keys()):
        path = REPO + name
        texts[path] = (ROOT / path).read_text(encoding="utf-8")
        expected[path] = FIXED_REPOSITORIES[name]
    state_path = REPO + SESSION_STATE_REPOSITORY
    texts[state_path] = (ROOT / state_path).read_text(encoding="utf-8")
    expected[state_path] = 1

    assert only_clock_timestamp_problems(texts, expected) == []


def test_the_open_findings_are_exactly_the_known_ones():
    # A pre-transaction time that decides an acceptance is reported, not
    # accepted. No finding is open now: the class OPEN_FINDING is unused. A
    # future finding is recorded in OPEN_FINDINGS (and its entries use the
    # class); fixing it removes both.
    assert OPEN_FINDINGS == ()
    for path in sorted(TIME_USES.keys()):
        for function in sorted(TIME_USES[path].keys()):
            for entry in TIME_USES[path][function]:
                assert entry[2] != "OPEN_FINDING", (path, function)
    for path in sorted(ALLOWED_CAPTURES.keys()):
        for entry in ALLOWED_CAPTURES[path]:
            assert entry[3] != "OPEN_FINDING", (path, entry[1])
    assert "OPEN_FINDING" in EXTRA_CLASSES
    assert "OPEN_FINDING" in CAPTURE_CLASSES


def test_every_class_in_the_table_is_known_and_has_a_reason():
    for path in sorted(TIME_USES.keys()):
        for function in sorted(TIME_USES[path].keys()):
            for entry in TIME_USES[path][function]:
                assert check_entry(path + " " + function, entry) == []


# CONTROLS (synthetic source text, no file is written)

SYNTHETIC_PATH = "carelog/security/synthetic_module.py"


def has_problem(problems, text):
    # True if any problem message contains the text
    for problem in problems:
        if text in problem:
            return True
    return False


def synthetic_problems(source, table=None):
    if table is None:
        table = {}
    return check_time_uses({SYNTHETIC_PATH: scan_source(source)}, table)


def test_control_a_new_sql_clock_in_a_time_free_file_is_found():
    source = 'SQL = "SELECT 1 WHERE expires_at > (CURRENT_TIMESTAMP AT TIME ZONE \'UTC\')"\n'

    problems = time_free_problems({SYNTHETIC_PATH: source})

    assert len(problems) == 1
    assert "current_timestamp" in problems[0]


def test_control_a_second_clock_timestamp_in_a_fixed_statement_is_found():
    source = (
        'SQL = "SELECT 1 WHERE a > pg_catalog.clock_timestamp() '
        'AND b > pg_catalog.clock_timestamp()"\n'
    )

    problems = only_clock_timestamp_problems({SYNTHETIC_PATH: source}, {SYNTHETIC_PATH: 1})

    assert len(problems) == 1
    assert "number of clock_timestamp" in problems[0]


def test_control_another_sql_clock_in_a_fixed_statement_is_found():
    source = 'SQL = "SELECT 1 WHERE a > pg_catalog.clock_timestamp() AND b > now()"\n'

    problems = only_clock_timestamp_problems({SYNTHETIC_PATH: source}, {SYNTHETIC_PATH: 1})

    assert len(problems) == 1
    assert "forbidden SQL time token now" in problems[0]


def test_control_now_in_new_sql_is_an_unclassified_occurrence():
    problems = synthetic_problems('SQL = "SELECT now()"\n')

    assert problems == [SYNTHETIC_PATH + ": file in scope with time uses but no entry"]
    table = {SYNTHETIC_PATH: {"other": [("now", 1, "STAMP", "x")]}}
    problems = synthetic_problems('SQL = "SELECT now()"\n', table)
    assert has_problem(problems, "unclassified occurrence")


def test_control_datetime_now_in_an_unclassified_function_is_found():
    source = (
        "from datetime import datetime, timezone\n"
        "def decide():\n"
        "    return datetime.now(timezone.utc)\n"
    )
    table = {SYNTHETIC_PATH: {"other": [("datetime.now", 1, "BUSINESS", "x")]}}

    problems = synthetic_problems(source, table)

    assert has_problem(problems, "decide datetime.now: unclassified occurrence")


def test_control_step_bounds_read_before_work_and_loaded_inside_it_is_a_capture():
    source = (
        "def issue(clock, connect):\n"
        "    lowest, highest = get_step_bounds(read_clock(clock))\n"
        "    def work(cursor):\n"
        "        return insert(cursor, lowest, highest)\n"
        "    return _run_with_retries(connect, work, 3)\n"
    )

    captures = find_captures(source)
    names = []
    for outer, nested, name, line in captures:
        names.append(name)
    problems = check_captures(
        {SYNTHETIC_PATH: captures}, {}, {SYNTHETIC_PATH: ("issue",)}
    )

    assert sorted(names) == ["highest", "lowest"]
    assert has_problem(problems, "unlisted captured pre-transaction time")
    assert has_problem(problems, "must have none")


def test_control_a_time_read_inside_work_is_no_capture():
    source = (
        "def issue(clock, connect):\n"
        "    def work(cursor):\n"
        "        lowest, highest = get_step_bounds(read_clock(clock))\n"
        "        return insert(cursor, lowest, highest)\n"
        "    return _run_with_retries(connect, work, 3)\n"
    )

    assert find_captures(source) == []


def test_control_a_time_parameter_loaded_in_a_passed_function_is_a_capture():
    source = (
        "def store(cursor_factory, now):\n"
        "    def work(cursor):\n"
        "        return write(cursor, to_database_time(now))\n"
        "    return run(cursor_factory, work)\n"
    )

    captures = find_captures(source)

    assert len(captures) == 1
    assert captures[0][2] == "now"


def test_control_a_new_file_with_a_time_use_is_unclassified():
    scanned = {SYNTHETIC_PATH: scan_source('SQL = "SELECT clock_timestamp()"\n')}

    problems = check_time_uses(scanned, {})

    assert problems == [SYNTHETIC_PATH + ": file in scope with time uses but no entry"]


def test_control_a_stale_table_entry_is_found():
    table = {SYNTHETIC_PATH: {"gone": [("read_clock", 1, "GUARD", "x")]}}

    problems = synthetic_problems("def present():\n    return 1\n", table)

    assert has_problem(problems, "stale table entry")
    problems = check_time_uses({}, table)
    assert has_problem(problems, "not in scope")


def test_control_a_count_mismatch_an_empty_reason_and_an_unknown_class_are_found():
    source = "def f(clock):\n    read_clock(clock)\n    read_clock(clock)\n"

    mismatch = synthetic_problems(source, {SYNTHETIC_PATH: {"f": [("read_clock", 1, "GUARD", "x")]}})
    empty = synthetic_problems(source, {SYNTHETIC_PATH: {"f": [("read_clock", 2, "GUARD", "  ")]}})
    unknown = synthetic_problems(source, {SYNTHETIC_PATH: {"f": [("read_clock", 2, "SAFE", "x")]}})

    assert has_problem(mismatch, "count 1 in the table, 2 found")
    assert has_problem(empty, "empty reason")
    assert has_problem(unknown, "unknown class SAFE")


def test_control_time_time_is_not_a_budget_monotonic_use():
    source = "import time\ndef f():\n    return time.time()\n"
    table = {SYNTHETIC_PATH: {"f": [("time.time", 1, "BUDGET_MONOTONIC", "x")]}}

    problems = synthetic_problems(source, table)

    assert has_problem(problems, "only for the monotonic clock")


def test_control_a_guard_whose_value_is_used_is_found():
    source = "def f(clock):\n    now = read_clock(clock)\n    return now\n"
    table = {SYNTHETIC_PATH: {"f": [("read_clock", 1, "GUARD", "x")]}}

    problems = synthetic_problems(source, table)

    assert has_problem(problems, "GUARD is only for a call whose value is discarded")


def test_control_the_real_operation_budget_passes_as_budget_monotonic():
    path = "carelog/config/operation_budget.py"
    scanned = {path: scan_source((ROOT / path).read_text(encoding="utf-8"))}

    problems = check_time_uses(scanned, {path: TIME_USES[path]})

    assert problems == []
    for function in TIME_USES[path]:
        for entry in TIME_USES[path][function]:
            assert entry[2] == "BUDGET_MONOTONIC"


def test_control_a_stamp_and_a_discarded_guard_pass():
    source = (
        "SQL = \"UPDATE t SET updated_at = (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')\"\n"
        "def f(clock):\n"
        "    read_clock(clock)\n"
    )
    table = {
        SYNTHETIC_PATH: {
            MODULE_FUNCTION: [("current_timestamp", 1, "STAMP", "updated_at stamp")],
            "f": [("read_clock", 1, "GUARD", "broken clock guard")],
        }
    }

    assert synthetic_problems(source, table) == []


def test_control_localtimestamp_is_not_counted_as_localtime_and_now_needs_a_call():
    assert sql_token_counts("SELECT LOCALTIMESTAMP") == {"localtimestamp": 1}
    assert sql_token_counts("SELECT localtime, current_time, current_timestamp") == {
        "localtime": 1,
        "current_time": 1,
        "current_timestamp": 1,
    }
    assert sql_token_counts("SELECT now()") == {"now": 1}
    assert sql_token_counts("SELECT NOW ( )") == {"now": 1}
    assert sql_token_counts("a known value and a now_value column") == {}
    assert sql_token_counts("SELECT clock_timestamp(), TIMEOFDAY(), current_date") == {
        "clock_timestamp": 1,
        "timeofday": 1,
        "current_date": 1,
    }
