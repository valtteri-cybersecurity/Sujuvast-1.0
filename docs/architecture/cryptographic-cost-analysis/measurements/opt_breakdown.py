"""SEC-COST-01: split the modelled saving between the optimizations.

Uses the constants and load tables of cost_model.py. Prints, for every load
and profile, the monthly KMS requests of one organization that each
optimization removes. Run it from this directory:

    PYTHONDONTWRITEBYTECODE=1 python3 opt_breakdown.py > opt-breakdown.json
"""

import json
import sys

import cost_model as model


def breakdown(load, profile):
    identity = profile["identity_fields"]
    record = profile["record_fields"]
    visits_per_week = load["visits"] / model.WEEKS_PER_MONTH
    row = identity + 1 + model.DESCRIPTION_SHARE
    distinct_clients = min(load["clients"], visits_per_week * model.DISTINCT_CLIENT_SHARE)
    groups = load["clients"] * model.REPORT_GROUPS_PER_CLIENT

    result = {}

    # OPT-02: fields that the view does not show.
    summary_before = load["summary_opens"] * visits_per_week * row
    summary_after = load["summary_opens"] * load["users"]
    list_before = load["client_list_opens"] * load["clients"] * record
    list_after = load["client_list_opens"] * load["clients"] * identity
    edited_fields = 1.5
    if record == 0:
        edited_fields = 0
    edit_before = load["client_edits"] * record * 2
    edit_after = load["client_edits"] * edited_fields
    result["OPT-02"] = (
        (summary_before - summary_after)
        + (list_before - list_after)
        + (edit_before - edit_after)
    )

    # OPT-03: one unwrap for every distinct envelope of a request.
    calendar_before = load["calendar_opens"] * visits_per_week * row
    calendar_after = load["calendar_opens"] * (
        distinct_clients * identity
        + load["users"]
        + visits_per_week * model.DESCRIPTION_SHARE
    )
    result["OPT-03"] = calendar_before - calendar_after

    # OPT-04: numeric reports without client identities.
    report_before = load["reports"] * groups * (identity + 1)
    report_after = load["reports"] * (0.5 * load["clients"] * identity + load["users"])
    result["OPT-04"] = report_before - report_after

    # OPT-05: the entry form asks only for what it shows.
    form_before = load["entry_form_opens"] * (
        load["clients"] * record + load["planned_visits"] * row
    )
    form_after = load["entry_form_opens"] * load["clients"] * identity
    result["OPT-05"] = form_before - form_after

    result["naive"] = model.naive_requests(load, profile)
    result["optimized"] = model.optimized_requests(load, profile, False)
    result["grouped"] = model.optimized_requests(load, profile, True)
    result["sum_of_parts"] = (
        result["OPT-02"] + result["OPT-03"] + result["OPT-04"] + result["OPT-05"]
    )
    result["calendar_open_before"] = visits_per_week * row
    result["calendar_open_after"] = calendar_after / load["calendar_opens"]
    return result


def main():
    output = {}
    for load_name in ("light", "normal", "heavy"):
        load = model.LOADS[load_name]
        for profile_name in ("nimimalli", "alias_encrypted", "alias_plain"):
            values = breakdown(load, model.PROFILES[profile_name])
            rounded = {}
            for key in values:
                rounded[key] = round(values[key], 1)
            output[load_name + "/" + profile_name] = rounded
    json.dump(output, sys.stdout, indent=1, sort_keys=True)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
