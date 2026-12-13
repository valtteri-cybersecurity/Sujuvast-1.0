"""DSQL-COST-01: monthly AWS cost model of Sujuvast 1.0 on Aurora DSQL.

Run from the repository root: python3 -I docs/dsql/live/cost_model.py

The eu-north-1 prices are imported from infra/cost/cost_model.py (AWS Price
List API, read 2026-12-11), so no price is kept twice. The Aurora DSQL and
KMS numbers below were read from the AWS pricing pages on 2026-12-13; DSQL
has no published eu-north-1 price, so the US East price is used and marked.
No network call is made. USD, without VAT.

Classification of every number:
    MEASURED   none yet (the dpu command of dsql_dev.sh will give the first)
    CODE       KMS calls read from the code by agent B (commit 9053102)
    ESTIMATE   usage assumptions and forecasts for encryption not yet wired
"""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PRICE_FILE = ROOT / "infra" / "cost" / "cost_model.py"


def load_prices():
    spec = importlib.util.spec_from_file_location("infra_cost_model", PRICE_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


P = load_prices()

# Aurora DSQL (pricing page 2026-12-13; US East, eu-north-1 not listed).
DSQL_DPU_MILLION = 8.00
DSQL_STORAGE_GB = 0.33
DSQL_FREE_DPU = 100000
DSQL_FREE_STORAGE_GB = 1.0
# AWS Backup of DSQL: estimate with the PITR storage price of the example (0.10).
BACKUP_GB = 0.10
# KMS (pricing page 2026-12-13): 1.00 per key, +1.00 for each of the first two
# rotations (maximum 3.00 per key), 3.00 per million symmetric requests.
KMS_ROTATION_STEP = 1.00
KMS_ROTATION_MAX_STEPS = 2
# CloudTrail: first copy of management events free; S3 storage of the logs.
TRAIL_S3_MONTH = 0.01
INTERFACE_ENDPOINTS = 3  # KMS, SES, DSQL (agent C, option A)

# ESTIMATE: DPU per API request. Replace with the measured value of smoke-sql.
DPU_PER_REQUEST = 5.0
# ESTIMATE: share of Lambda invocations that are cold starts (1 KMS Decrypt each, CODE).
COLD_START_SHARE = 0.02

# Usage scenarios per active user and month (ESTIMATE).
# KMS calls per user: agent B. Alias model with OPT-02..05 is about 2 160;
# light and heavy scale the same mix. "now" is the code today (22, MFA only).
SCENARIOS = {
    "light": {"requests": 500, "kms": 540, "emails": 2},
    "normal": {"requests": 2000, "kms": 2160, "emails": 5},
    "heavy": {"requests": 6000, "kms": 6480, "emails": 10},
}
KMS_KEYS_1_0 = 4  # business-field, authenticator-seed, recovery-code-digest, alias-lookup-digest
USER_COUNTS = (1, 10, 100, 500, 1000)
GIB = 1024 * 1024 * 1024


def above(value, free):
    if value <= free:
        return 0.0
    return value - free


def production_costs(users, scenario, endpoint_azs, kms_rotations):
    usage = SCENARIOS[scenario]
    requests = users * usage["requests"]
    costs = {}

    dpu = requests * DPU_PER_REQUEST
    storage_gb = users * P.DATA_GB_PER_USER
    costs["dsql"] = (
        above(dpu, DSQL_FREE_DPU) / 1000000 * DSQL_DPU_MILLION
        + above(storage_gb, DSQL_FREE_STORAGE_GB) * DSQL_STORAGE_GB
    )
    costs["backup"] = storage_gb * BACKUP_GB

    gb_seconds = requests * P.LAMBDA_SECONDS * P.LAMBDA_GB
    costs["lambda"] = (
        above(requests, P.LAMBDA_FREE_REQUESTS) * P.LAMBDA_REQUEST
        + above(gb_seconds, P.LAMBDA_FREE_GB_SECONDS) * P.LAMBDA_ARM_GB_SECOND
    )
    costs["api_gateway"] = requests / 1000000 * P.HTTP_API_MILLION

    rotation_steps = kms_rotations
    if rotation_steps > KMS_ROTATION_MAX_STEPS:
        rotation_steps = KMS_ROTATION_MAX_STEPS
    key_price = P.KMS_KEY_VERSION + rotation_steps * KMS_ROTATION_STEP
    kms_calls = users * usage["kms"] + requests * COLD_START_SHARE
    costs["kms"] = KMS_KEYS_1_0 * key_price + above(kms_calls, P.KMS_FREE_REQUESTS) * P.KMS_REQUEST

    costs["ses"] = users * usage["emails"] * P.SES_RECIPIENT
    log_gb = requests * P.LOG_BYTES_PER_REQUEST / GIB
    costs["cloudwatch"] = above(log_gb, P.LOGS_FREE_GB) * P.LOG_INGEST_GB + log_gb * P.LOG_STORAGE_GB
    costs["cloudtrail"] = TRAIL_S3_MONTH
    costs["route53"] = P.HOSTED_ZONE
    egress_gb = requests * P.EGRESS_BYTES_PER_REQUEST / GIB
    costs["transfer_frontend"] = above(egress_gb, P.INTERNET_FREE_GB) * P.INTERNET_OUT_GB
    costs["vpc_endpoints"] = INTERFACE_ENDPOINTS * endpoint_azs * P.ENDPOINT_AZ_HOUR * P.HOURS_PER_MONTH
    costs["_kms_calls"] = kms_calls
    costs["_dpu"] = dpu
    return costs


def total(costs):
    amount = 0.0
    for name in costs:
        if not name.startswith("_"):
            amount = amount + costs[name]
    return amount


def print_table(title, endpoint_azs, kms_rotations):
    print(title)
    print("users | " + " | ".join(SCENARIOS) + " | $/user (normal) | KMS calls (normal) | DPU (normal)")
    for users in USER_COUNTS:
        cells = []
        for scenario in SCENARIOS:
            cells.append("%.2f" % total(production_costs(users, scenario, endpoint_azs, kms_rotations)))
        normal = production_costs(users, "normal", endpoint_azs, kms_rotations)
        print(
            "%d | %s | %.3f | %d | %d"
            % (users, " | ".join(cells), total(normal) / users, normal["_kms_calls"], normal["_dpu"])
        )
    print("")


def print_breakdown(users, endpoint_azs):
    costs = production_costs(users, "normal", endpoint_azs, 0)
    parts = []
    for name in costs:
        if not name.startswith("_"):
            parts.append("%s=%.2f" % (name, costs[name]))
    print("breakdown, %d users, normal, %d endpoint AZ: %s" % (users, endpoint_azs, ", ".join(parts)))


def main():
    print_table("Option B (no VPC), no KMS auto-rotation", 0, 0)
    print_table("Option A (VPC, KMS+SES+DSQL endpoints, 1 AZ), no KMS auto-rotation", 1, 0)
    print_table("Option A (VPC, 2 AZ), no KMS auto-rotation", 2, 0)
    print_table("Option B, KMS auto-rotation after year 2 (3.00 per key)", 0, 2)
    print_breakdown(1, 0)
    print_breakdown(1000, 0)
    print_breakdown(1000, 2)


if __name__ == "__main__":
    main()
