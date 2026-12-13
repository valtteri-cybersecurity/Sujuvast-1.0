"""DSQL-AUTO-01 gate of the DSQL live workflow: run cap and DPU limit.

Reads one JSON document on stdin and prints one result line. Exit status 0
lets the run go on; any other status stops it. Anything unexpected stops the
run (fail closed): malformed input, a missing field, a run still in progress.

    runs           the GitHub API list of today's runs of the workflow
                   (--run-id, --now, --max-runs, --min-gap-minutes)
    completed-ids  the ids of today's other completed runs, one a line
                   (--run-id, --now)
    runtime-ran    the GitHub API job list of one run: prints 1 when its job
                   --job-name ran (not skipped), else 0
    dpu            aws cloudwatch get-metric-statistics TotalDPU Sum since
                   00:00 UTC (--limit, --reserve, --runtime-runs)

Agent C: no TotalDPU data point at all after runtime runs today is not read as
zero use; the run stops.

The DPU metric arrives with a delay of a few minutes, so a run starts only
when the previous run ended at least --min-gap-minutes ago, and --reserve DPU
of the next run is counted before it starts. Billing data is not used here:
the monthly AWS budget alarm covers it.
"""

import argparse
import json
import sys
from datetime import datetime
from datetime import timezone


def stop(message: str) -> int:
    print("GATE        STOP     " + message)
    return 1


def parse_time(value: object) -> datetime:
    """Parse an ISO 8601 UTC time such as 2026-12-13T10:00:00Z."""
    if not isinstance(value, str) or not value.endswith("Z"):
        raise ValueError("not a UTC time")
    parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    return parsed.replace(tzinfo=timezone.utc)


def check_runs(document: object, run_id: int, now: datetime, max_runs: int, min_gap_minutes: int) -> int:
    if not isinstance(document, dict) or not isinstance(document.get("workflow_runs"), list):
        return stop("the run list is malformed")
    today = now.strftime("%Y-%m-%d")
    count = 0
    seen_self = False
    last_end = None
    for run in document["workflow_runs"]:
        if not isinstance(run, dict):
            return stop("the run list is malformed")
        try:
            created = parse_time(run.get("created_at"))
            updated = parse_time(run.get("updated_at"))
        except ValueError:
            return stop("a run has no valid time")
        if created.strftime("%Y-%m-%d") != today:
            continue
        count = count + 1
        if run.get("id") == run_id:
            seen_self = True
            continue
        if run.get("status") == "in_progress":
            return stop("another run is in progress")
        if run.get("status") == "completed":
            if last_end is None or updated > last_end:
                last_end = updated
    if not seen_self:
        return stop("this run is not in the list")
    if count > max_runs:
        return stop("daily run cap reached (" + str(count) + " > " + str(max_runs) + ")")
    if last_end is not None:
        gap = (now - last_end).total_seconds() / 60
        if gap < min_gap_minutes:
            return stop("the previous run ended " + str(int(gap)) + " min ago; wait for the DPU metric")
    print("RUN-CAP     PASS     run " + str(count) + " of " + str(max_runs) + " today")
    return 0


def completed_ids(document: object, run_id: int, now: datetime) -> int:
    if not isinstance(document, dict) or not isinstance(document.get("workflow_runs"), list):
        return stop("the run list is malformed")
    today = now.strftime("%Y-%m-%d")
    lines = []
    for run in document["workflow_runs"]:
        if not isinstance(run, dict):
            return stop("the run list is malformed")
        try:
            created = parse_time(run.get("created_at"))
        except ValueError:
            return stop("a run has no valid time")
        identifier = run.get("id")
        if isinstance(identifier, bool) or not isinstance(identifier, int):
            return stop("a run has no valid id")
        if created.strftime("%Y-%m-%d") == today and identifier != run_id and run.get("status") == "completed":
            lines.append(str(identifier))
    for line in lines:
        print(line)
    return 0


def runtime_ran(document: object, job_name: str) -> int:
    if not isinstance(document, dict) or not isinstance(document.get("jobs"), list):
        return stop("the job list is malformed")
    ran = "0"
    for job in document["jobs"]:
        if not isinstance(job, dict):
            return stop("the job list is malformed")
        if job.get("name") == job_name and job.get("conclusion") != "skipped":
            ran = "1"
    print(ran)
    return 0


def check_dpu(document: object, limit: float, reserve: float, runtime_runs: int) -> int:
    if not isinstance(document, dict) or document.get("Label") != "TotalDPU":
        return stop("the DPU answer is malformed")
    points = document.get("Datapoints")
    if not isinstance(points, list):
        return stop("the DPU answer has no data point list")
    total = 0.0
    for point in points:
        if not isinstance(point, dict):
            return stop("a DPU data point is malformed")
        value = point.get("Sum")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
            return stop("a DPU data point has no valid sum")
        total = total + value
    if runtime_runs > 0 and len(points) == 0:
        return stop("no TotalDPU data point after " + str(runtime_runs) + " runtime run(s) today; the metric is not reliable")
    if total + reserve > limit:
        return stop("DPU today " + str(round(total)) + " + reserve " + str(round(reserve)) + " > " + str(round(limit)))
    print("DPU-TODAY   PASS     " + str(round(total)) + " DPU (limit " + str(round(limit)) + ", reserve " + str(round(reserve)) + ")")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("runs", "completed-ids", "runtime-ran", "dpu"))
    parser.add_argument("--job-name", default="")
    parser.add_argument("--runtime-runs", type=int, default=-1)
    parser.add_argument("--run-id", type=int, default=0)
    parser.add_argument("--now", default="")
    parser.add_argument("--max-runs", type=int, default=6)
    parser.add_argument("--min-gap-minutes", type=int, default=20)
    parser.add_argument("--limit", type=float, default=2000.0)
    parser.add_argument("--reserve", type=float, default=500.0)
    arguments = parser.parse_args()
    try:
        document = json.load(sys.stdin)
    except ValueError:
        return stop("the input is not JSON")
    if arguments.mode == "runtime-ran":
        if arguments.job_name == "":
            return stop("--job-name is required")
        return runtime_ran(document, arguments.job_name)
    if arguments.mode == "dpu":
        if arguments.runtime_runs < 0:
            return stop("--runtime-runs is required")
        return check_dpu(document, arguments.limit, arguments.reserve, arguments.runtime_runs)
    try:
        now = parse_time(arguments.now)
    except ValueError:
        return stop("--now is not a UTC time")
    if arguments.mode == "completed-ids":
        return completed_ids(document, arguments.run_id, now)
    return check_runs(document, arguments.run_id, now, arguments.max_runs, arguments.min_gap_minutes)


if __name__ == "__main__":
    sys.exit(main())
