"""SEC-COST-01: print opt-breakdown.json as one line for every load and profile."""

import json
import sys


def main():
    with open(sys.argv[1], encoding="utf-8") as handle:
        data = json.load(handle)
    for name in sorted(data):
        values = data[name]
        gap = values["naive"] - values["optimized"] - values["sum_of_parts"]
        print(
            name,
            "naive", values["naive"],
            "optimized", values["optimized"],
            "grouped", values["grouped"],
            "gap", round(gap, 1),
        )
        print(
            "   OPT-02", values["OPT-02"],
            "OPT-03", values["OPT-03"],
            "OPT-04", values["OPT-04"],
            "OPT-05", values["OPT-05"],
            "calendar/open", values["calendar_open_before"], values["calendar_open_after"],
        )


if __name__ == "__main__":
    main()
