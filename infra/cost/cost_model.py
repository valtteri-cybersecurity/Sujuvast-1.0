"""Monthly cost model of Sujuvast 1.0 (CLOUD-COST-01, D1-R).

Run: python3 -I infra/cost/cost_model.py

Prices: AWS Price List API, region eu-north-1 (Stockholm), offer files
published 2026-11-04 ... 2026-12-11, read on 2026-12-11. USD, without VAT.
Items marked OPEN could not be confirmed for eu-north-1 and are not presented
as Stockholm prices. The model makes no network call.
"""

HOURS_PER_MONTH = 730
FINNISH_VAT = 0.255

# eu-north-1 prices (Price List usage type in the comment).
ACU_HOUR = 0.14  # EUN1-Aurora:ServerlessV2Usage
AURORA_STORAGE_GB = 0.11  # EUN1-Aurora:StorageUsage
AURORA_IO_MILLION = 0.21  # EUN1-Aurora:StorageIOUsage
AURORA_BACKUP_GB = 0.02  # EUN1-Aurora:BackupUsage, above the free allocation
ENDPOINT_AZ_HOUR = 0.0105  # EUN1-VpcEndpoint-Hours
ENDPOINT_GB = 0.01  # EUN1-VpcEndpoint-Bytes
LAMBDA_ARM_GB_SECOND = 0.0000133334  # EUN1-Lambda-GB-Second-ARM, tier 1
LAMBDA_REQUEST = 0.0000002  # EUN1-Request-ARM
HTTP_API_MILLION = 1.06  # EUN1-ApiGatewayHttpRequest
KMS_KEY_VERSION = 1.00  # eu-north-1-KMS-Keys
KMS_REQUEST = 0.000003  # eu-north-1-KMS-Requests
SES_RECIPIENT = 0.0001  # EUN1-Recipients
LOG_INGEST_GB = 0.54  # EUN1-DataProcessing-Bytes
LOG_STORAGE_GB = 0.028  # EUN1-TimedStorage-ByteHrs
ALARM_MONTH = 0.10  # EUN1-CW:AlarmMonitorUsage
SECRET_MONTH = 0.40  # EUN1-AWSSecretsManager-Secrets
HOSTED_ZONE = 0.50  # HostedZone (global), first 25 zones
INTERNET_OUT_GB = 0.09  # EUN1-DataTransfer-Out-Bytes, first 10 TB
DNS_FIREWALL_QUERY = 0.0000006  # EUN1-DNS-FirewallQueries, first 1 billion
DNS_FIREWALL_DOMAIN = 0.0005  # EUN1-DNS-FirewallDomainName, per domain and month
# OPEN: Step Functions state transitions (key rotation, a few dozen a month)
# were not read for eu-north-1; the volume stays inside the free allowance.
# OPEN: S3 Standard first 50 TB and CloudFront are not in the files read.
# Their use stays inside the always-free allowances in every scenario here.
# Not counted: the existing hosted zone sujuvast.fi (already paid, 0.50),
# the SST state bucket and parameters (well below one cent), KMS key
# rotations (+1.00 per key and rotation, see infra/design/handover-agent-a.md).

# Always-free monthly allowances.
LAMBDA_FREE_REQUESTS = 1000000
LAMBDA_FREE_GB_SECONDS = 400000
KMS_FREE_REQUESTS = 20000
LOGS_FREE_GB = 5.0
ALARMS_FREE = 10
INTERNET_FREE_GB = 100.0

# Usage of one active user in one month (assumptions).
REQUESTS_PER_USER = 2000
LAMBDA_SECONDS = 0.2
LAMBDA_GB = 1.0
KMS_CALLS_PER_USER = 100  # MFA seed only: about 60 sign-ins
AURORA_IO_PER_REQUEST = 30
LOG_BYTES_PER_REQUEST = 2048
EMAILS_PER_USER = 5
EGRESS_BYTES_PER_REQUEST = 50000
DATA_GB_PER_USER = 0.02
DNS_QUERIES_PER_REQUEST = 3
DNS_ALLOWLIST_DOMAINS = 10

# Active Aurora hours per month and average ACU while active. The pause comes
# 5 minutes after the last connection, so every session adds that tail.
AURORA_ACTIVITY = {
    0: (0.0, 0.5),
    1: (11.0, 0.5),  # 44 sessions x (10 min use + 5 min tail)
    10: (176.0, 0.5),  # about 8 h on 22 working days
    100: (360.0, 0.75),  # about 12 h every day
}

KMS_KEYS = 2
ALARMS = 8
USER_COUNTS = (0, 1, 10, 100)
GIB = 1024 * 1024 * 1024


def above(value: float, free: float) -> float:
    """Return the part above the free allowance."""
    if value <= free:
        return 0.0
    return value - free


def application_costs(users: int) -> dict:
    """Return the costs that every option shares (production-like stage)."""
    requests = users * REQUESTS_PER_USER
    gb_seconds = requests * LAMBDA_SECONDS * LAMBDA_GB
    log_gb = requests * LOG_BYTES_PER_REQUEST / GIB
    egress_gb = requests * EGRESS_BYTES_PER_REQUEST / GIB
    costs = {}
    costs["lambda"] = (
        above(requests, LAMBDA_FREE_REQUESTS) * LAMBDA_REQUEST
        + above(gb_seconds, LAMBDA_FREE_GB_SECONDS) * LAMBDA_ARM_GB_SECOND
    )
    costs["api_gateway"] = requests / 1000000 * HTTP_API_MILLION
    costs["kms_keys"] = KMS_KEYS * KMS_KEY_VERSION
    costs["kms_requests"] = above(users * KMS_CALLS_PER_USER, KMS_FREE_REQUESTS) * KMS_REQUEST
    costs["ses"] = users * EMAILS_PER_USER * SES_RECIPIENT
    costs["cloudwatch"] = (
        above(log_gb, LOGS_FREE_GB) * LOG_INGEST_GB
        + log_gb * LOG_STORAGE_GB
        + above(ALARMS, ALARMS_FREE) * ALARM_MONTH
    )
    costs["internet_out"] = above(egress_gb, INTERNET_FREE_GB) * INTERNET_OUT_GB
    return costs


def aurora_costs(users: int, hours_factor: float) -> dict:
    """Return the Aurora costs. hours_factor scales the active hours."""
    activity = AURORA_ACTIVITY[users]
    hours = activity[0] * hours_factor
    storage_gb = users * DATA_GB_PER_USER
    if storage_gb < 1.0:
        storage_gb = 1.0
    costs = {}
    costs["aurora_compute"] = hours * activity[1] * ACU_HOUR
    costs["aurora_storage"] = storage_gb * AURORA_STORAGE_GB
    costs["aurora_io"] = (
        users * REQUESTS_PER_USER * AURORA_IO_PER_REQUEST / 1000000 * AURORA_IO_MILLION
    )
    # Automated backups up to the cluster size are free.
    costs["aurora_backup"] = 0.0
    # The master user password is managed by RDS in Secrets Manager (R-22).
    costs["master_secret"] = SECRET_MONTH
    return costs


def dns_firewall_costs(users: int, hours: float) -> dict:
    """Return the DNS Firewall cost (allowlist, every other name blocked)."""
    costs = {}
    queries = users * REQUESTS_PER_USER * DNS_QUERIES_PER_REQUEST
    costs["dns_firewall"] = (
        queries * DNS_FIREWALL_QUERY
        + DNS_ALLOWLIST_DOMAINS * DNS_FIREWALL_DOMAIN * hours / HOURS_PER_MONTH
    )
    return costs


def endpoint_costs(az_count: int, hours: float) -> dict:
    """Return the cost of the KMS and SES interface endpoints.

    The processed data is a few megabytes a month, below one cent.
    """
    costs = {}
    costs["privatelink"] = 2 * az_count * hours * ENDPOINT_AZ_HOUR
    costs["privatelink_data"] = 0.01 * ENDPOINT_GB
    return costs


def merge(parts: list) -> dict:
    """Merge cost dictionaries."""
    result = {}
    for part in parts:
        for name in part:
            if name in result:
                result[name] = result[name] + part[name]
            else:
                result[name] = part[name]
    return result


def total(costs: dict) -> float:
    """Return the sum of the items."""
    result = 0.0
    for name in costs:
        result = result + costs[name]
    return result


def option_costs(option: str, users: int) -> dict:
    """Return the monthly costs of one option for a number of active users."""
    application = application_costs(users)
    dns = dns_firewall_costs(users, HOURS_PER_MONTH)
    if option == "A":
        return merge([application, aurora_costs(users, 1.0), endpoint_costs(1, HOURS_PER_MONTH), dns])
    if option == "B":
        return merge([application, aurora_costs(users, 1.0), endpoint_costs(2, HOURS_PER_MONTH), dns])
    if option == "C":
        # REJECTED in D1-R2 (IPv6 egress). Kept only for the comparison.
        return merge([application, aurora_costs(users, 1.0), dns])
    if option == "D":
        # The stage exists 60 h a month; the keys stay.
        up_hours = 60.0
        factor = 1.0
        if AURORA_ACTIVITY[users][0] > up_hours:
            factor = up_hours / AURORA_ACTIVITY[users][0]
        aurora = aurora_costs(users, factor)
        aurora["aurora_storage"] = aurora["aurora_storage"] * up_hours / HOURS_PER_MONTH
        aurora["master_secret"] = SECRET_MONTH * up_hours / HOURS_PER_MONTH
        return merge([application, aurora, endpoint_costs(1, up_hours), dns_firewall_costs(users, up_hours)])
    if option == "E":
        # Local PostgreSQL. AWS integration tests 4 x 2 h a month.
        test_hours = 8.0
        aurora = {}
        aurora["aurora_compute"] = test_hours * 0.5 * ACU_HOUR
        aurora["aurora_storage"] = AURORA_STORAGE_GB * test_hours / HOURS_PER_MONTH
        aurora["master_secret"] = SECRET_MONTH * test_hours / HOURS_PER_MONTH
        keys = {}
        keys["kms_keys"] = KMS_KEYS * KMS_KEY_VERSION
        return merge([keys, aurora, endpoint_costs(1, test_hours), dns_firewall_costs(0, test_hours)])
    raise ValueError("unknown option")


def main() -> None:
    print("option | " + " | ".join(("0 users", "1 user", "10 users", "100 users")))
    for option in ("A", "B", "C", "D", "E"):
        cells = []
        for users in USER_COUNTS:
            cells.append("%.2f" % total(option_costs(option, users)))
        print(option + " | " + " | ".join(cells))
    print("VAT %.1f %% is added on top of every figure." % (FINNISH_VAT * 100))
    print("Budgets: development 15.00, production 30.00 (alerts, not caps).")
    for users in USER_COUNTS:
        with_vat = total(option_costs("A", users)) * (1 + FINNISH_VAT)
        print("production A with VAT, %d users: %.2f" % (users, with_vat))
    print("development E with VAT: %.2f" % (total(option_costs("E", 1)) * (1 + FINNISH_VAT)))
    print("development D with VAT, 1 user: %.2f" % (total(option_costs("D", 1)) * (1 + FINNISH_VAT)))
    print("A, 1 user:", option_costs("A", 1))


if __name__ == "__main__":
    main()
