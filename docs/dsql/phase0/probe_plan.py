"""The active experiment plan of phase 0 under the zero-cost decision (plan section 17.16).

One table says for every probe id: its suite, its AWS phase (approval order P1C, P1, P2, P3,
P4, P5, P7), its logical group (T1 ... T5), the security controls it gives evidence for
(numbers of plan section 17.6) and its state:

- ACTIVE   part of the zero-cost run path.
- OPTIONAL runs only with its own flag and a separate approval in the budget ledger.
- GATED    a reduced form that runs only after calibration, with its own flag and a
           separate approval in the budget ledger.
- REMOVED  not runnable from this tool. The control stays OPEN or UNVERIFIED. A removed
           probe is never reported as passed.

The load caps are upper bounds per probe and statement class. The load guard of
dsql_probe_lib enforces them at run time and the cost gate plans with them, so a probe can
never use more statements than the gate has priced. The numbers are estimates made from the
probe code before any real run; they are tightened after the P1 calibration.

No AWS call, no network, no database in this file.
"""

STATE_ACTIVE = "ACTIVE"
STATE_OPTIONAL = "OPTIONAL"
STATE_GATED = "GATED"
STATE_REMOVED = "REMOVED"

# The approval order. P1C is the calibration half of P1. P6 (RV-11) does not exist any more.
PHASE_ORDER = ("P1C", "P1", "P2", "P3", "P4", "P5", "P7")

GROUPS = {
    "T0": "environment: calibration, setup and teardown",
    "T1": "C-15 and the handling of a compromised connection",
    "T2": "SECURITY DEFINER, runtime privileges and catalog validation",
    "T3": "OCC, transactions, concurrency and integrity",
    "T4": "SQL features, data types, indexes and migrations",
    "T5": "TLS, IAM, token handling, logging protection and timeouts",
}

# Connection caps of section 17.16: ten for the RV-02 cohort, four for every other probe.
MAX_CONNECTIONS_DEFAULT = 4
MAX_CONNECTIONS_RV02 = 10
# The calibration uses one connection at a time.
MAX_CONNECTIONS_CALIBRATION = 1

STATEMENT_CLASSES = ("connect", "read", "write", "ddl", "other")
DEFAULT_CAPS = {"connect": 25, "read": 120, "write": 80, "ddl": 120, "other": 10}

# The calibration of section 17.16: at most 100 statements in all, on one connection at a time.
CALIBRATION_CAPS = {"connect": 6, "read": 32, "write": 32, "ddl": 12, "other": 0}
CALIBRATION_MAX_STATEMENTS = 100

# What the runner itself may run before the first probe (the marker check).
RUNNER_CAPS = {"connect": 2, "read": 10, "write": 0, "ddl": 0, "other": 0}
# Statements that the restore hook may run after a load stop (the same number as
# dsql_probe_lib.CLEANUP_RESERVE_STATEMENTS). They are priced as DDL, once per phase.
CLEANUP_RESERVE_STATEMENTS = 150

CAP_OVERRIDES = {
    "CAL-01": CALIBRATION_CAPS,
    "SETUP": {"connect": 70, "read": 80, "write": 40, "ddl": 100, "other": 10},
    "TEARDOWN": {"connect": 5, "read": 30, "write": 10, "ddl": 260, "other": 10},
    "TT-01": {"connect": 25, "read": 240, "write": 80, "ddl": 120, "other": 10},
    # seed_records(300) inserts row by row.
    "TO-01": {"connect": 25, "read": 120, "write": 400, "ddl": 120, "other": 10},
    "TO-02": {"connect": 25, "read": 120, "write": 400, "ddl": 120, "other": 10},
    # MG-02 polls new connections while an IAM mapping change propagates (up to 60 s and 120 s).
    "MG-02": {"connect": 150, "read": 120, "write": 80, "ddl": 120, "other": 10},
    # The race probes open two workers per round and seed rows.
    "DG-03": {"connect": 50, "read": 120, "write": 80, "ddl": 120, "other": 10},
    "OC-02": {"connect": 50, "read": 120, "write": 220, "ddl": 120, "other": 10},
    "OC-06": {"connect": 50, "read": 120, "write": 220, "ddl": 120, "other": 10},
    "OC-07": {"connect": 50, "read": 120, "write": 220, "ddl": 120, "other": 10},
    "OC-10": {"connect": 60, "read": 120, "write": 160, "ddl": 120, "other": 10},
    "OC-11": {"connect": 50, "read": 120, "write": 140, "ddl": 120, "other": 10},
    "OC-12": {"connect": 25, "read": 120, "write": 140, "ddl": 120, "other": 10},
    "RV-07": {"connect": 25, "read": 120, "write": 380, "ddl": 260, "other": 10},
    "DG-05": {"connect": 10, "read": 80, "write": 20, "ddl": 60, "other": 10},
    "OC-08": {"connect": 25, "read": 220, "write": 300, "ddl": 120, "other": 10},
    "RV-01": {"connect": 300, "read": 60, "write": 20, "ddl": 60, "other": 10},
    "RV-01M": {"connect": 150, "read": 60, "write": 20, "ddl": 60, "other": 10},
    "RV-02": {"connect": 40, "read": 1900, "write": 30, "ddl": 250, "other": 10},
    "RV-04": {"connect": 25, "read": 260, "write": 30, "ddl": 120, "other": 10},
    "RV-08": {"connect": 50, "read": 520, "write": 80, "ddl": 520, "other": 10},
    "RV-09": {"connect": 60, "read": 200, "write": 1600, "ddl": 220, "other": 10},
    "RV-10": {"connect": 90, "read": 950, "write": 120, "ddl": 620, "other": 10},
}

REASON_KMS = "needs a customer managed KMS key, which is billed (section 17.16)"
REASON_AUDIT = "needs paid audit log delivery (section 17.16)"
REASON_LIMITS = "highest load of the suite and documents AWS limits only (section 17.16)"
REASON_PAIRS = "not implemented: waits for the operation pair matrix of agent A"

# (probe id, suite, phase, group, controls, state, note)
PLAN_ROWS = (
    ("CAL-01", "calibration", "P1C", "T0", (), STATE_ACTIVE, "DPU calibration, at most 100 statements"),
    ("SETUP", "setup", "P1", "T0", (), STATE_ACTIVE, ""),
    ("TLS-01", "transport", "P1", "T5", (2,), STATE_ACTIVE, ""),
    ("TT-01", "transport", "P1", "T5", (14,), STATE_ACTIVE, "readability only; STRONGER needs TT-02 and AU-01"),
    ("PR-01", "privileges", "P2", "T2", (5, 31), STATE_ACTIVE, ""),
    ("PR-02", "privileges", "P2", "T2", (5, 31), STATE_ACTIVE, ""),
    ("PR-03", "privileges", "P2", "T2", (3, 4), STATE_ACTIVE, ""),
    ("PR-04", "privileges", "P2", "T2", (3, 6), STATE_ACTIVE, ""),
    ("PR-05", "privileges", "P2", "T4", (33,), STATE_ACTIVE, ""),
    ("CT-01", "catalog", "P2", "T2", (13,), STATE_ACTIVE, ""),
    ("CT-02", "catalog", "P2", "T2", (12, 13), STATE_ACTIVE, ""),
    ("TO-01", "timeouts", "P2", "T5", (24, 25), STATE_ACTIVE, ""),
    ("MG-01", "ddl", "P2", "T4", (), STATE_ACTIVE, "DDL rules of the baseline"),
    ("DF-01", "definer", "P3", "T2", (9,), STATE_ACTIVE, ""),
    ("DF-02", "definer", "P3", "T2", (10,), STATE_ACTIVE, ""),
    ("DF-03", "definer", "P3", "T2", (7,), STATE_ACTIVE, "FAIL is a BLOCKER for the activation boundary"),
    ("DF-04", "definer", "P3", "T2", (9,), STATE_ACTIVE, ""),
    ("DF-05", "definer", "P3", "T2", (6, 7), STATE_ACTIVE, ""),
    ("DF-06", "definer", "P3", "T2", (11,), STATE_ACTIVE, ""),
    ("DF-07", "definer", "P3", "T4", (9, 26), STATE_ACTIVE, ""),
    ("DF-08", "definer", "P3", "T4", (), STATE_ACTIVE, "records PL/pgSQL support, not used by the design"),
    ("DF-09", "definer", "P3", "T2", (30,), STATE_ACTIVE, ""),
    ("MG-02", "ddl", "P3", "T4", (), STATE_ACTIVE, "interrupted baseline and resume"),
    ("DG-01", "digest", "P3", "T4", (18,), STATE_ACTIVE, ""),
    ("DG-02", "digest", "P3", "T4", (18,), STATE_ACTIVE, ""),
    ("DG-04", "digest", "P3", "T4", (18,), STATE_ACTIVE, ""),
    ("DG-05", "digest", "P3", "T4", (18,), STATE_ACTIVE, "reduced: 500 rows, 10 lookups per predicate"),
    ("DG-06", "digest", "P3", "T4", (38,), STATE_ACTIVE, ""),
    ("OC-01", "occ", "P4", "T3", (17, 19, 21), STATE_ACTIVE, ""),
    ("OC-02", "occ", "P4", "T3", (19, 21, 22), STATE_ACTIVE, ""),
    ("OC-06", "occ", "P4", "T3", (19, 20, 21), STATE_ACTIVE, ""),
    ("OC-07", "occ", "P4", "T3", (19, 21), STATE_ACTIVE, ""),
    ("OC-08", "occ", "P4", "T3", (21, 24), STATE_ACTIVE, "reduced: at most 60 flood transactions per variant"),
    ("OC-09", "occ", "P4", "T3", (21, 27), STATE_ACTIVE, ""),
    ("OC-10", "occ", "P4", "T3", (21, 27), STATE_ACTIVE, ""),
    ("OC-11", "occ", "P4", "T3", (28,), STATE_ACTIVE, ""),
    ("OC-12", "occ", "P4", "T3", (29,), STATE_ACTIVE, ""),
    ("DG-03", "digest", "P4", "T3", (17, 27, 28), STATE_ACTIVE, ""),
    ("TO-02", "timeouts", "P4", "T3", (25, 27), STATE_ACTIVE, ""),
    ("RV-01", "revocation", "P5", "T1", (1, 32), STATE_ACTIVE, ""),
    ("RV-01M", "revocation", "P5", "T1", (32,), STATE_OPTIONAL, "operator-run IAM deny; needs --manual-o1"),
    ("RV-02", "revocation", "P5", "T1", (32,), STATE_ACTIVE, "four pre-opened connections per round"),
    ("RV-03", "revocation", "P5", "T1", (32,), STATE_ACTIVE, ""),
    ("RV-04", "revocation", "P5", "T1", (32,), STATE_ACTIVE, ""),
    ("RV-05", "revocation", "P5", "T1", (32,), STATE_ACTIVE, ""),
    ("RV-06", "revocation", "P5", "T1", (32,), STATE_ACTIVE, ""),
    ("RV-07", "revocation", "P5", "T1", (32,), STATE_GATED, "reduced cross join only; needs --rv07-reduced"),
    ("RV-08", "revocation", "P5", "T1", (32,), STATE_ACTIVE, "one pre-opened connection per round"),
    ("RV-09", "revocation", "P5", "T1", (11, 32), STATE_ACTIVE, ""),
    ("RV-10", "revocation", "P5", "T1", (32,), STATE_ACTIVE, "one bypass path at a time"),
    ("RV-12", "revocation", "P5", "T1", (32,), STATE_ACTIVE, ""),
    ("TEARDOWN", "teardown", "P7", "T0", (), STATE_ACTIVE, ""),
    ("RV-11", "kms", "", "T1", (32,), STATE_REMOVED, REASON_KMS + "; O6 key-disable containment stays UNVERIFIED"),
    ("LM-01", "limits", "", "T5", (25,), STATE_REMOVED, REASON_LIMITS + "; limits accepted from AWS documentation, not measured"),
    ("TT-02", "", "", "T5", (14, 15), STATE_REMOVED, REASON_AUDIT + "; bind-parameter transport stays UNVERIFIED"),
    ("AU-01", "", "", "T5", (14, 40), STATE_REMOVED, REASON_AUDIT + "; audit of privilege changes stays UNVERIFIED"),
    ("OC-03", "", "", "T3", (19, 21), STATE_REMOVED, REASON_PAIRS),
    ("OC-04", "", "", "T3", (19, 21), STATE_REMOVED, REASON_PAIRS),
    ("OC-05", "", "", "T3", (19, 21), STATE_REMOVED, REASON_PAIRS),
)

# Suites that no command line may start. `all` mixes phases, so it is not a zero-cost run path.
REFUSED_SUITES = {
    "kms": "the kms suite (RV-11) is removed from the active plan: " + REASON_KMS,
    "limits": "the limits suite (LM-01) is removed from the active plan: " + REASON_LIMITS,
    "all": "--suite all mixes the phases: run one approved phase at a time",
}

# Probes with long idle waits. If the calibration shows that an idle connection is metered,
# they need a separate approval like an OPTIONAL probe.
IDLE_HEAVY_PROBES = ("RV-02", "RV-04", "RV-08")

# The security controls of section 17.6 that no active phase 0 probe covers.
CONTROLS_WITHOUT_ACTIVE_PROBE = {
    8: "AWS SCP review, no probe",
    15: "TT-02 removed (paid audit delivery): UNVERIFIED",
    16: "existing PostgreSQL tests",
    23: "full-schema suite S6 only",
    34: "existing PostgreSQL tests",
    35: "existing PostgreSQL tests",
    36: "existing PostgreSQL tests",
    37: "configuration review, no probe",
    39: "SCP and boundary review, no probe",
    40: "AU-01 removed (paid audit delivery): stays a claim",
    41: "decision, no probe",
}

CONTROL_COUNT = 41


def find_row(probe_id):
    """Return the plan row of a probe id, or None."""
    for row in PLAN_ROWS:
        if row[0] == probe_id:
            return row
    return None


def probe_state(probe_id):
    row = find_row(probe_id)
    if row is None:
        return ""
    return row[5]


def probe_phase(probe_id):
    row = find_row(probe_id)
    if row is None:
        return ""
    return row[2]


def probe_note(probe_id):
    row = find_row(probe_id)
    if row is None:
        return ""
    return row[6]


def probe_caps(probe_id):
    """Return a new dictionary with the cap of every statement class for the probe."""
    source = CAP_OVERRIDES.get(probe_id, DEFAULT_CAPS)
    caps = {}
    for name in STATEMENT_CLASSES:
        caps[name] = int(source.get(name, 0))
    return caps


def max_connections(probe_id):
    """Return how many connections the probe may have open at the same time."""
    if probe_id == "RV-02":
        return MAX_CONNECTIONS_RV02
    if probe_id == "CAL-01":
        return MAX_CONNECTIONS_CALIBRATION
    return MAX_CONNECTIONS_DEFAULT


def phase_probe_ids(phase, states):
    """Return the probe ids of a phase whose state is one of `states`, in plan order."""
    ids = []
    for row in PLAN_ROWS:
        if row[2] == phase and row[5] in states:
            ids.append(row[0])
    return ids


def suite_phase_probe_ids(suite_name, phase):
    """Return the runnable probe ids (not REMOVED) of a suite in a phase, in plan order."""
    ids = []
    for row in PLAN_ROWS:
        if row[1] == suite_name and row[2] == phase and row[5] != STATE_REMOVED:
            ids.append(row[0])
    return ids


def sum_caps(probe_ids):
    """Return the summed caps per statement class for a list of probe ids."""
    total = {}
    for name in STATEMENT_CLASSES:
        total[name] = 0
    for probe_id in probe_ids:
        caps = probe_caps(probe_id)
        for name in STATEMENT_CLASSES:
            total[name] = total[name] + caps[name]
    return total


def approval_caps(probe_ids):
    """Return everything an approval of these probes can let run, per statement class.

    The probe caps, the runner's own marker check once per probe (each probe may be its own
    run) and the restore reserve after a load stop. The cost gate prices exactly this.
    """
    total = sum_caps(probe_ids)
    for name in STATEMENT_CLASSES:
        total[name] = total[name] + RUNNER_CAPS[name] * len(probe_ids)
    total["ddl"] = total["ddl"] + CLEANUP_RESERVE_STATEMENTS
    return total


def controls_with_active_probe():
    """Return the sorted control numbers that at least one runnable probe gives evidence for."""
    found = []
    for row in PLAN_ROWS:
        if row[5] == STATE_REMOVED:
            continue
        for number in row[4]:
            if number not in found:
                found.append(number)
    found.sort()
    return found


def open_controls():
    """Return (probe id, controls, note) for every removed probe: these controls stay open."""
    rows = []
    for row in PLAN_ROWS:
        if row[5] == STATE_REMOVED:
            rows.append((row[0], row[4], row[6]))
    return rows
