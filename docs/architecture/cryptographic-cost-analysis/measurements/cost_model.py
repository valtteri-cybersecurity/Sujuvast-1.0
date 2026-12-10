"""SEC-COST-01 cost model.

Turns the measured per-operation KMS counts into monthly request volumes and
costs. Every assumption is a named constant or a row of LOADS, so the model
can be re-run with other values. Prices are the eu-north-1 rows of the AWS
Price List (awskms, published 2026-11-25).

    python3 cost_model.py <output.json>
"""

import json
import sys

PRICE_PER_REQUEST = 0.000003
PRICE_PER_KEY_MONTH = 1.0
FREE_REQUESTS_PER_MONTH = 20000
PRODUCTION_KEYS = 2

ORGANIZATION_COUNTS = (1, 10, 50, 100, 500, 1000, 5000, 10000)

WEEKS_PER_MONTH = 4.35
# Share of visits that have a free text description.
DESCRIPTION_SHARE = 0.3
# Share of new visits that are saved with a note.
NOTE_ON_CREATE_SHARE = 0.3
# Average non-empty encrypted fields of a Nimimalli client (2 to 7).
NIMIMALLI_FILLED_FIELDS = 5
# Share of the visits of a week that belong to distinct clients.
DISTINCT_CLIENT_SHARE = 0.7
# (worker, service, client) groups of a monthly report per active client.
REPORT_GROUPS_PER_CLIENT = 1.3
NOTES_PER_NOTE_VIEW = 3
EXPENSE_ROWS_PER_VIEW = 10
EXPENSE_DESCRIPTION_SHARE = 0.5
# Nimimalli only: share of visits with free text trip legs, legs per trip.
TRIP_SHARE = 0.5
LEGS_PER_TRIP = 2
# Share of opened visits whose trip legs are read.
MIXED_ALIAS_SHARE = 0.7

# One organization, one month.
LOADS = {
    "light": {
        "users": 1,
        "clients": 15,
        "visits": 60,
        "logins": 20,
        "calendar_opens": 100,
        "summary_opens": 20,
        "entry_form_opens": 60,
        "planned_visits": 15,
        "client_list_opens": 20,
        "client_detail_opens": 30,
        "client_creates": 1,
        "client_edits": 2,
        "visit_detail_opens": 60,
        "notes_written": 30,
        "note_views": 60,
        "reports": 4,
        "expenses": 5,
        "expense_views": 4,
        "cold_starts": 300,
    },
    "normal": {
        "users": 2,
        "clients": 40,
        "visits": 200,
        "logins": 66,
        "calendar_opens": 440,
        "summary_opens": 88,
        "entry_form_opens": 200,
        "planned_visits": 50,
        "client_list_opens": 110,
        "client_detail_opens": 200,
        "client_creates": 3,
        "client_edits": 10,
        "visit_detail_opens": 300,
        "notes_written": 150,
        "note_views": 300,
        "reports": 12,
        "expenses": 20,
        "expense_views": 12,
        "cold_starts": 600,
    },
    "heavy": {
        "users": 5,
        "clients": 120,
        "visits": 800,
        "logins": 260,
        "calendar_opens": 2600,
        "summary_opens": 520,
        "entry_form_opens": 800,
        "planned_visits": 200,
        "client_list_opens": 650,
        "client_detail_opens": 1000,
        "client_creates": 10,
        "client_edits": 40,
        "visit_detail_opens": 1500,
        "notes_written": 800,
        "note_views": 1600,
        "reports": 60,
        "expenses": 80,
        "expense_views": 60,
        "cold_starts": 1500,
    },
}

# Encrypted fields of the client identity that a list, a calendar row or a
# report row shows, and of the whole client record.
PROFILES = {
    "nimimalli": {"identity_fields": 2, "record_fields": NIMIMALLI_FILLED_FIELDS, "trip_text": True},
    "alias_encrypted": {"identity_fields": 1, "record_fields": 1, "trip_text": False},
    "alias_plain": {"identity_fields": 0, "record_fields": 0, "trip_text": False},
}


def auth_requests(load):
    """The implemented chain: one Decrypt for every completed MFA login."""
    return load["logins"]


def naive_requests(load, profile):
    """One KMS call for every encrypted field value that the current queries touch."""
    identity = profile["identity_fields"]
    record = profile["record_fields"]
    visits_per_week = load["visits"] / WEEKS_PER_MONTH
    row = identity + 1 + DESCRIPTION_SHARE
    total = 0.0
    total += load["calendar_opens"] * visits_per_week * row
    total += load["summary_opens"] * visits_per_week * row
    # The entry form reads the client list and every planned visit.
    total += load["entry_form_opens"] * (load["clients"] * record + load["planned_visits"] * row)
    total += load["client_list_opens"] * load["clients"] * record
    total += load["client_detail_opens"] * record
    total += load["client_creates"] * record
    # A row level revision: every field is opened and sealed again.
    total += load["client_edits"] * record * 2
    total += load["visits"] * (DESCRIPTION_SHARE + NOTE_ON_CREATE_SHARE)
    total += load["visit_detail_opens"] * DESCRIPTION_SHARE
    total += load["notes_written"]
    total += load["note_views"] * NOTES_PER_NOTE_VIEW
    groups = load["clients"] * REPORT_GROUPS_PER_CLIENT
    total += load["reports"] * groups * (identity + 1)
    total += load["expenses"] * EXPENSE_DESCRIPTION_SHARE
    total += load["expense_views"] * EXPENSE_ROWS_PER_VIEW * EXPENSE_DESCRIPTION_SHARE
    if profile["trip_text"]:
        legs = TRIP_SHARE * LEGS_PER_TRIP * 2
        total += load["visits"] * legs
        total += load["visit_detail_opens"] * legs
    return total


def optimized_requests(load, profile, grouped):
    """Request level deduplication, only the needed fields, no identities in
    numeric reports. With grouped=True the identity fields of a client are one
    envelope and the contact fields another one.
    """
    identity = profile["identity_fields"]
    record = profile["record_fields"]
    if grouped:
        if identity > 1:
            identity = 1
        if record > 2:
            record = 2
    visits_per_week = load["visits"] / WEEKS_PER_MONTH
    distinct_clients = min(load["clients"], visits_per_week * DISTINCT_CLIENT_SHARE)
    total = 0.0
    total += load["calendar_opens"] * (
        distinct_clients * identity + load["users"] + visits_per_week * DESCRIPTION_SHARE
    )
    total += load["summary_opens"] * load["users"]
    # The entry form needs the client names and no field of the planned visits.
    total += load["entry_form_opens"] * load["clients"] * identity
    total += load["client_list_opens"] * load["clients"] * identity
    total += load["client_detail_opens"] * record
    total += load["client_creates"] * record
    edited_fields = 1.5
    if grouped:
        edited_fields = 1
    if record == 0:
        edited_fields = 0
    total += load["client_edits"] * edited_fields
    total += load["visits"] * (DESCRIPTION_SHARE + NOTE_ON_CREATE_SHARE)
    total += load["visit_detail_opens"] * DESCRIPTION_SHARE
    total += load["notes_written"]
    total += load["note_views"] * NOTES_PER_NOTE_VIEW
    # Half of the reports show client identities, the others only workers.
    total += load["reports"] * (0.5 * load["clients"] * identity + load["users"])
    total += load["expenses"] * EXPENSE_DESCRIPTION_SHARE
    total += load["expense_views"] * EXPENSE_ROWS_PER_VIEW * EXPENSE_DESCRIPTION_SHARE
    if profile["trip_text"]:
        legs = TRIP_SHARE * LEGS_PER_TRIP * 2
        total += load["visits"] * legs
        total += load["visit_detail_opens"] * legs
    return total


def per_organization_requests():
    table = {}
    for load_name in LOADS:
        load = LOADS[load_name]
        row = {}
        row["v1_mfa_only"] = auth_requests(load)
        for profile_name in PROFILES:
            profile = PROFILES[profile_name]
            base = auth_requests(load)
            row[profile_name + "_naive"] = round(base + naive_requests(load, profile))
            row[profile_name + "_optimized"] = round(
                base + optimized_requests(load, profile, False)
            )
            row[profile_name + "_optimized_grouped"] = round(
                base + optimized_requests(load, profile, True)
            )
        table[load_name] = row
    return table


def cost_row(organizations, requests_per_organization, shared_cold_start_requests):
    requests = organizations * requests_per_organization + shared_cold_start_requests
    billable = requests - FREE_REQUESTS_PER_MONTH
    if billable < 0:
        billable = 0
    fixed = PRODUCTION_KEYS * PRICE_PER_KEY_MONTH
    with_free = fixed + billable * PRICE_PER_REQUEST
    without_free = fixed + requests * PRICE_PER_REQUEST
    return {
        "organizations": organizations,
        "requests_per_month": round(requests),
        "fixed_usd": fixed,
        "request_usd_with_free_tier": round(billable * PRICE_PER_REQUEST, 2),
        "total_usd_month_with_free_tier": round(with_free, 2),
        "total_usd_month_without_free_tier": round(without_free, 2),
        "total_usd_year_with_free_tier": round(with_free * 12, 2),
        "usd_per_organization_month": round(with_free / organizations, 4),
    }


def scenario_tables(per_organization):
    tables = {}
    variants = (
        "v1_mfa_only",
        "alias_plain_naive",
        "alias_plain_optimized",
        "alias_encrypted_naive",
        "alias_encrypted_optimized",
        "nimimalli_naive",
        "nimimalli_optimized",
        "nimimalli_optimized_grouped",
    )
    for load_name in LOADS:
        # Runtime secrets (two HMAC keys) are decrypted once per cold start.
        cold_start_requests = LOADS[load_name]["cold_starts"] * 2
        for variant in variants:
            rows = []
            for organizations in ORGANIZATION_COUNTS:
                rows.append(
                    cost_row(
                        organizations,
                        per_organization[load_name][variant],
                        cold_start_requests,
                    )
                )
            tables[load_name + "/" + variant] = rows
        for suffix in ("naive", "optimized"):
            mixed = (
                MIXED_ALIAS_SHARE * per_organization[load_name]["alias_encrypted_" + suffix]
                + (1 - MIXED_ALIAS_SHARE) * per_organization[load_name]["nimimalli_" + suffix]
            )
            rows = []
            for organizations in ORGANIZATION_COUNTS:
                rows.append(cost_row(organizations, mixed, cold_start_requests))
            tables[load_name + "/mixed_70_alias_30_nimimalli_" + suffix] = rows
    return tables


def rotation_costs():
    """Fixed key cost per month for the two production keys."""
    return {
        "no_rotation_yet_year_1": PRODUCTION_KEYS * 1.0,
        "kms_automatic_rotation_year_2": PRODUCTION_KEYS * 2.0,
        "kms_automatic_rotation_year_3_onwards": PRODUCTION_KEYS * 3.0,
        "application_epoch_rotation_yearly_3_month_overlap_average": round(
            PRODUCTION_KEYS * (1.0 + 3.0 / 12.0), 2
        ),
    }


def per_organization_key_costs():
    rows = []
    for organizations in ORGANIZATION_COUNTS:
        rows.append(
            {
                "organizations": organizations,
                "one_key_per_organization_usd_month": organizations * 1.0,
                "two_keys_per_organization_usd_month": organizations * 2.0,
                "two_keys_with_kms_rotation_year_3_usd_month": organizations * 6.0,
            }
        )
    return rows


def main():
    per_organization = per_organization_requests()
    output = {
        "requests_per_organization_month": per_organization,
        "scenarios": scenario_tables(per_organization),
        "rotation_fixed_usd_month": rotation_costs(),
        "per_organization_keys": per_organization_key_costs(),
    }
    text = json.dumps(output, indent=1, sort_keys=True)
    if len(sys.argv) > 1:
        with open(sys.argv[1], "w", encoding="ascii") as handle:
            handle.write(text + "\n")
    print(json.dumps(per_organization, indent=1, sort_keys=True))
    print(json.dumps(output["rotation_fixed_usd_month"], sort_keys=True))
    wanted = (
        "normal/v1_mfa_only",
        "light/alias_encrypted_naive",
        "normal/alias_plain_naive",
        "normal/alias_plain_optimized",
        "normal/alias_encrypted_naive",
        "normal/alias_encrypted_optimized",
        "normal/nimimalli_naive",
        "normal/nimimalli_optimized",
        "normal/nimimalli_optimized_grouped",
        "normal/mixed_70_alias_30_nimimalli_naive",
        "normal/mixed_70_alias_30_nimimalli_optimized",
        "heavy/alias_encrypted_naive",
        "heavy/alias_encrypted_optimized",
        "heavy/nimimalli_naive",
        "heavy/nimimalli_optimized",
        "light/nimimalli_naive",
        "light/nimimalli_optimized",
    )
    for name in wanted:
        print("==", name)
        for row in output["scenarios"][name]:
            print(
                "  ",
                row["organizations"],
                row["requests_per_month"],
                row["total_usd_month_with_free_tier"],
                row["total_usd_month_without_free_tier"],
                row["total_usd_year_with_free_tier"],
                row["usd_per_organization_month"],
            )


if __name__ == "__main__":
    main()
