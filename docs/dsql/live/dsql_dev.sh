#!/usr/bin/env bash
# DSQL-LIVE-01R: operator script for the Sujuvast Aurora DSQL development cluster.
#
# Owner: agent A. One self-contained file: it runs in AWS CloudShell (eu-north-1,
# the console session gives the AWS identity) or on a workstation (profile
# sujuvast-dev). Every command is read-only unless it is given --apply.
# Nothing creates a billed resource; the cluster already exists.
#
# Usage:  bash dsql_dev.sh COMMAND --cluster-id ID [--apply] [options]
#
# Commands, in the order of a first run:
#   connect-check      read-only: TCP, TLS verify-full and host name, SELECT 1 as admin
#   inventory          read-only AWS state: identity, cluster, policy, budgets, trails, roles
#   bootstrap-iam      IAM boundary, runtime and migrator roles (--apply)
#   bootstrap-db       database roles, IAM mappings, synthetic schema (--apply)
#   access-checks      IAM and privilege negative tests (--apply; restores itself)
#   smoke-sql          runtime role: CRUD, organization scope, privileges, OCC, token expiry
#   dev-suite          all of connect-check .. smoke-sql in one run, results to a file (--apply)
#   dpu                TotalDPU of the cluster from CloudWatch (free API)
#   rollback           remove everything bootstrap made, with a catalog proof (--apply)
#   create-trail       management-event CloudTrail trail + private S3 bucket (--apply)
#   diagnose-network   TCP path with third-party controls (local network problems)
#   root-cert          download Amazon Root CA 1 and check its SHA-256 fingerprint
#
# Secrets: tokens and temporary credentials live only in shell variables and in
# the environment of one child process (psql or aws). They are never printed,
# written to a file or given as a command line argument. Never use "bash -x".

set -euo pipefail
case $- in
  *x*) printf 'STOP: never run this script with bash -x (it would print tokens)\n' >&2; exit 2 ;;
esac
umask 077

REGION="eu-north-1"
ADMIN_PROFILE="${SUJUVAST_AWS_PROFILE-sujuvast-dev}"
IAM_PATH="/sujuvast-dev/"
BOUNDARY_NAME="sujuvast-dev-dsql-boundary"
RUNTIME_ROLE="sujuvast-dev-dsql-runtime"
MIGRATOR_ROLE="sujuvast-dev-dsql-migrator"
RUNTIME_PROFILE="sujuvast-dev-runtime"
MIGRATOR_PROFILE="sujuvast-dev-migrator"
RUNTIME_DB_ROLE="carelog_app"
MIGRATOR_DB_ROLE="carelog_migrator"
SMOKE_SCHEMA="live_smoke"
ROLE_SESSION_SECONDS="3600"
TOKEN_SECONDS="900"
# Admin tokens live 5 minutes (agent C, CloudShell condition).
ADMIN_TOKEN_SECONDS="300"
ROOT_CERT_URL="https://www.amazontrust.com/repository/AmazonRootCA1.pem"
ROOT_CERT_SHA256="8E:CD:E6:88:4F:3D:87:B1:12:5B:A3:1A:C3:FC:B1:3D:70:16:DE:7F:57:CC:90:4F:E1:CB:97:C6:AE:98:19:6E"
ROOT_CERT="${HOME}/.config/sujuvast/dsql/AmazonRootCA1.pem"
TCP_TIMEOUT_SECONDS="6"
# shellcheck disable=SC2054  # the commas belong to the AWS CLI tag syntax
TAGS=(Key=project,Value=sujuvast Key=environment,Value=dev Key=managed-by,Value=dsql-live-01)

COMMAND=""
CLUSTER_ID="${SUJUVAST_DSQL_CLUSTER_ID:-}"
APPLY="no"
HOURS="24"
THIRD_PARTY="yes"
CLOUDSHELL="no"
if [ "${AWS_EXECUTION_ENV:-}" = "CloudShell" ]; then CLOUDSHELL="yes"; fi

say() { printf '%s\n' "$*"; }
fail() { printf 'STOP: %s\n' "$*" >&2; exit 2; }
result() { printf '%-11s %-8s %s\n' "$1" "$2" "$3"; }

usage() {
  awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "${BASH_SOURCE[0]}"
  exit 2
}

parse_arguments() {
  if [ "$#" -lt 1 ]; then usage; fi
  COMMAND="$1"
  shift
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --cluster-id) CLUSTER_ID="${2:-}"; shift 2 ;;
      --apply) APPLY="yes"; shift ;;
      --root-cert) ROOT_CERT="${2:-}"; shift 2 ;;
      --hours) HOURS="${2:-}"; shift 2 ;;
      --no-third-party) THIRD_PARTY="no"; shift ;;
      --cloudshell) CLOUDSHELL="yes"; shift ;;
      -h|--help) usage ;;
      *) fail "unknown option $1" ;;
    esac
  done
  # CloudShell has no named profile: the console session is the identity.
  if [ "${CLOUDSHELL}" = "yes" ]; then ADMIN_PROFILE=""; fi
}

check_cluster_id() {
  if [ -z "${CLUSTER_ID}" ]; then fail "--cluster-id is required"; fi
  if [ "${#CLUSTER_ID}" -gt 63 ]; then fail "invalid cluster id"; fi
  case "${CLUSTER_ID}" in
    *[!a-z0-9]*) fail "invalid cluster id" ;;
  esac
  ENDPOINT="${CLUSTER_ID}.dsql.${REGION}.on.aws"
}

refuse_libpq_variables() {
  # libpq reads PG* variables; any of them could redirect psql or add a password.
  local name
  for name in $(compgen -e); do
    case "${name}" in
      PG*) fail "unset the libpq variable ${name} first" ;;
    esac
  done
}

need_apply() {
  if [ "${APPLY}" != "yes" ]; then
    say "DRY RUN: nothing was changed. Run again with --apply to make the changes above."
    exit 0
  fi
}

aws_admin() {
  if [ -n "${ADMIN_PROFILE}" ]; then
    aws --profile "${ADMIN_PROFILE}" --region "${REGION}" "$@"
  else
    aws --region "${REGION}" "$@"
  fi
}

tcp_probe() {
  # Prints OPEN or CLOSED for host $1 port $2.
  if timeout "${TCP_TIMEOUT_SECONDS}" bash -c "exec 3<>/dev/tcp/$1/$2" 2>/dev/null; then
    echo "OPEN"
  else
    echo "CLOSED"
  fi
}

need_tools() {
  local tool
  for tool in aws psql openssl curl timeout; do
    if ! command -v "${tool}" >/dev/null 2>&1; then fail "${tool} is not installed"; fi
  done
}

# ---------------------------------------------------------------- TLS root

ensure_root_cert() {
  local fingerprint
  case "${ROOT_CERT}" in /*) ;; *) fail "--root-cert must be an absolute path" ;; esac
  mkdir -p "$(dirname "${ROOT_CERT}")"
  if [ ! -f "${ROOT_CERT}" ]; then
    curl -fsS --proto '=https' --tlsv1.2 --max-time 30 -o "${ROOT_CERT}.download" "${ROOT_CERT_URL}"
    mv "${ROOT_CERT}.download" "${ROOT_CERT}"
  fi
  fingerprint="$(openssl x509 -in "${ROOT_CERT}" -noout -fingerprint -sha256 | cut -d= -f2)"
  if [ "${fingerprint}" != "${ROOT_CERT_SHA256}" ]; then
    rm -f "${ROOT_CERT}"
    fail "the root certificate fingerprint does not match; the file was removed"
  fi
  chmod 0644 "${ROOT_CERT}"
}

cmd_root_cert() {
  ensure_root_cert
  result "ROOT-CERT" "PASS" "${ROOT_CERT} (Amazon Root CA 1, SHA-256 checked)"
}

tls_checks() {
  # TLS of the PostgreSQL port: the chain must end in Amazon Root CA 1 and the
  # certificate must name the endpoint; a wrong name must be refused.
  local output
  output="$(timeout 15 openssl s_client -starttls postgres -connect "${ENDPOINT}:5432" \
    -servername "${ENDPOINT}" -verify_hostname "${ENDPOINT}" -CAfile "${ROOT_CERT}" \
    -verify_return_error -brief </dev/null 2>&1 || true)"
  if printf '%s\n' "${output}" | grep -q 'Verification: OK'; then
    result "TLS-01" "PASS" "$(printf '%s\n' "${output}" | grep 'Protocol version' | head -1)"
  else
    result "TLS-01" "FAIL" "$(printf '%s\n' "${output}" | grep -i -E 'verify|error' | head -1)"
    fail "TLS verification failed; nothing is sent to the server"
  fi
  output="$(timeout 15 openssl s_client -starttls postgres -connect "${ENDPOINT}:5432" \
    -servername "${ENDPOINT}" -verify_hostname "wrong.${ENDPOINT}" -CAfile "${ROOT_CERT}" \
    -verify_return_error -brief </dev/null 2>&1 || true)"
  if printf '%s\n' "${output}" | grep -q 'Verification: OK'; then
    result "TLS-HOST" "FAIL" "a wrong host name was accepted"
    fail "host name verification does not work"
  fi
  result "TLS-HOST" "PASS" "a wrong host name is refused"
}

# ---------------------------------------------------------------- identities

resolve_account_and_cluster() {
  check_cluster_id
  local status protection caller_arn kind name
  ACCOUNT_ID="$(aws_admin sts get-caller-identity --query Account --output text)"
  read -r status protection CLUSTER_ARN < <(aws_admin dsql get-cluster --identifier "${CLUSTER_ID}" --query '[status,deletionProtectionEnabled,arn]' --output text)
  if [ "${status}" != "ACTIVE" ]; then fail "the cluster is not ACTIVE (${status})"; fi
  if [ "${protection}" != "True" ]; then fail "deletion protection must stay enabled on the dev cluster"; fi
  case "${CLUSTER_ARN}" in
    "arn:aws:dsql:${REGION}:${ACCOUNT_ID}:cluster/${CLUSTER_ID}") ;;
    *) fail "the cluster ARN does not match the account, region and id" ;;
  esac
  BOUNDARY_ARN="arn:aws:iam::${ACCOUNT_ID}:policy${IAM_PATH}${BOUNDARY_NAME}"
  RUNTIME_ROLE_ARN="arn:aws:iam::${ACCOUNT_ID}:role${IAM_PATH}${RUNTIME_ROLE}"
  MIGRATOR_ROLE_ARN="arn:aws:iam::${ACCOUNT_ID}:role${IAM_PATH}${MIGRATOR_ROLE}"

  # The trusted principal is the role (or user) of the owner's session, never
  # the account root and never a session ARN. CloudShell and "aws login" give
  # the same console role, so one trust policy serves both.
  caller_arn="$(aws_admin sts get-caller-identity --query Arn --output text)"
  kind="$(printf '%s' "${caller_arn}" | cut -d: -f6 | cut -d/ -f1)"
  name="$(printf '%s' "${caller_arn}" | cut -d: -f6 | cut -d/ -f2)"
  case "${name}" in
    "${RUNTIME_ROLE}"|"${MIGRATOR_ROLE}") fail "run this as the owner, not as a dsql role" ;;
  esac
  case "${kind}" in
    assumed-role) TRUSTED_PRINCIPAL_ARN="$(aws_admin iam get-role --role-name "${name}" --query Role.Arn --output text)" ;;
    user) TRUSTED_PRINCIPAL_ARN="${caller_arn}" ;;
    *) fail "the AWS root user or an unknown identity type cannot be the trusted principal" ;;
  esac
}

make_token() {
  # $1 identity: owner, runtime or migrator. $2 token: admin or user.
  # $3 optional lifetime in seconds. Prints the token on stdout only.
  local action="generate-db-connect-auth-token" seconds="${3:-${TOKEN_SECONDS}}"
  local role_arn credentials access secret session
  if [ "$2" = "admin" ]; then action="generate-db-connect-admin-auth-token"; fi
  if [ "$1" = "owner" ] && [ "$2" = "admin" ]; then seconds="${ADMIN_TOKEN_SECONDS}"; fi
  if [ "$1" = "owner" ]; then
    aws_admin dsql "${action}" --hostname "${ENDPOINT}" --expires-in "${seconds}"
    return
  fi
  if [ "$1" = "runtime" ]; then role_arn="${RUNTIME_ROLE_ARN}"; else role_arn="${MIGRATOR_ROLE_ARN}"; fi
  # Short role credentials (15 min), passed to one aws child process through
  # its environment only. The token is signed locally by the AWS CLI.
  credentials="$(aws_admin sts assume-role --role-arn "${role_arn}" --role-session-name "dsql-dev-$1" \
    --duration-seconds 900 --query 'Credentials.[AccessKeyId,SecretAccessKey,SessionToken]' --output text)"
  read -r access secret session <<< "${credentials}"
  credentials=""
  AWS_ACCESS_KEY_ID="${access}" AWS_SECRET_ACCESS_KEY="${secret}" AWS_SESSION_TOKEN="${session}" \
    aws --region "${REGION}" dsql "${action}" --hostname "${ENDPOINT}" --expires-in "${seconds}"
}

# ---------------------------------------------------------------- SQL helpers

PSQL_OPTIONS=(-X -q -A -t -v ON_ERROR_STOP=1 -v VERBOSITY=sqlstate)

conninfo() {
  printf 'host=%s port=5432 dbname=postgres user=%s sslmode=verify-full sslrootcert=%s connect_timeout=10 gssencmode=disable' \
    "${ENDPOINT}" "$1" "${ROOT_CERT}"
}

run_sql() {
  # $1 database user, $2 token, $3 one SQL statement (its own transaction).
  PGPASSWORD="$2" psql "$(conninfo "$1")" "${PSQL_OPTIONS[@]}" -c "$3"
}

try_sql() {
  # Like run_sql, but prints OK or the last line of the refusal (SQLSTATE).
  local output
  if output="$(PGPASSWORD="$2" psql "$(conninfo "$1")" "${PSQL_OPTIONS[@]}" -c "$3" 2>&1)"; then
    echo "OK"
  else
    printf '%s\n' "${output}" | tail -1 | cut -c1-90
  fi
}

# Reads get-event-selectors output on stdin; exit 0 when management events of
# both kinds are logged and KMS events are not excluded (agent C, R1).
SELECTOR_CHECK='
import json
import sys

data = json.load(sys.stdin)
accepted = False
for selector in data.get("EventSelectors") or []:
    if selector.get("IncludeManagementEvents") is True and selector.get("ReadWriteType") == "All":
        excluded = selector.get("ExcludeManagementEventSources") or []
        if "kms.amazonaws.com" not in excluded:
            accepted = True
for selector in data.get("AdvancedEventSelectors") or []:
    management = False
    narrowed = False
    for field in selector.get("FieldSelectors") or []:
        name = field.get("Field")
        if name == "eventCategory":
            if field.get("Equals") == ["Management"]:
                management = True
        else:
            # readOnly, eventSource or any other filter narrows the events.
            narrowed = True
    if management and not narrowed:
        accepted = True
if accepted:
    sys.exit(0)
sys.exit(1)
'

trail_ready() {
  # Prints the ARN of a suitable trail and returns 0, or returns 1.
  local arns arn logging
  arns="$(aws_admin cloudtrail describe-trails --no-include-shadow-trails \
    --query 'trailList[?IsMultiRegionTrail].TrailARN' --output text)"
  for arn in ${arns}; do
    logging="$(aws_admin cloudtrail get-trail-status --name "${arn}" --query IsLogging --output text)"
    if [ "${logging}" != "True" ]; then continue; fi
    if aws_admin cloudtrail get-event-selectors --trail-name "${arn}" --output json \
        | python3 -I -c "${SELECTOR_CHECK}"; then
      printf '%s' "${arn}"
      return 0
    fi
  done
  return 1
}

require_trail() {
  # Agent C (R1): before anything beyond the read-only connect-check there must
  # be a logging, multi-Region trail of this Region with all management events
  # (read and write) and no KMS exclusion. A stopped or shadow trail is not enough.
  if ! trail_ready >/dev/null; then
    fail "no logging multi-Region management-event trail: run create-trail (owner approval) first"
  fi
}

prepare_database_access() {
  need_tools
  resolve_account_and_cluster
  require_trail
  refuse_libpq_variables
  ensure_root_cert
}

# ---------------------------------------------------------------- connect-check

cmd_connect_check() {
  need_tools
  check_cluster_id
  refuse_libpq_variables
  result "IDENTITY" "info" "$(aws_admin sts get-caller-identity --query Arn --output text)"
  result "PSQL" "info" "$(psql --version)"
  if [ "$(tcp_probe "${ENDPOINT}" 5432)" != "OPEN" ]; then
    result "TCP-5432" "FAIL" "${ENDPOINT}:5432 does not answer from here"
    fail "no TCP path to 5432 (see README section 5)"
  fi
  result "TCP-5432" "PASS" "${ENDPOINT}:5432"
  ensure_root_cert
  tls_checks
  local token output
  token="$(make_token owner admin)"
  # Read-only: one SELECT and the client-side connection report.
  output="$(PGPASSWORD="${token}" psql "$(conninfo admin)" "${PSQL_OPTIONS[@]}" \
    -c '\conninfo' -c 'SELECT 1 AS connection_test' 2>&1 || true)"
  token=""
  if printf '%s\n' "${output}" | grep -q -x '1'; then
    result "SQL-01" "PASS" "SELECT 1 as admin over verify-full"
  else
    result "SQL-01" "FAIL" "$(printf '%s\n' "${output}" | tail -1 | cut -c1-90)"
    exit 1
  fi
  result "TLS-INFO" "info" "$(printf '%s\n' "${output}" | grep -o 'SSL connection.*' | head -1)"
  local trail
  if trail="$(trail_ready)"; then
    result "TRAIL" "PASS" "${trail}"
  else
    result "TRAIL" "MISSING" "no suitable trail; only connect-check may run (create-trail)"
  fi
  result "UTC" "info" "$(date -u +%Y-%m-%dT%H:%M:%SZ) (record this time: CloudTrail event history)"
}

# ---------------------------------------------------------------- inventory

cmd_inventory() {
  check_cluster_id
  local policy account cluster_arn
  result "CLI" "info" "$(aws --version 2>&1)"
  result "MODE" "info" "cloudshell=${CLOUDSHELL} profile=${ADMIN_PROFILE:-none}"
  if [ -x .venv/bin/python ]; then
    result "BOTOCORE" "info" "$(.venv/bin/python -I -c 'import botocore; print(botocore.__version__)' 2>&1)"
  fi
  result "IDENTITY" "info" "$(aws_admin sts get-caller-identity --query '[Account,Arn]' --output text)"
  result "CLUSTER" "info" "$(aws_admin dsql get-cluster --identifier "${CLUSTER_ID}" --query '[status,deletionProtectionEnabled,arn]' --output text)"
  result "ENCRYPT" "info" "$(aws_admin dsql get-cluster --identifier "${CLUSTER_ID}" --query 'encryptionDetails.[encryptionType,encryptionStatus]' --output text 2>&1)"
  if policy="$(aws_admin dsql get-cluster-policy --identifier "${CLUSTER_ID}" --query policy --output text 2>&1)"; then
    result "CL-POLICY" "info" "${policy}"
  else
    result "CL-POLICY" "info" "none or not readable: $(printf '%s' "${policy}" | tail -1)"
  fi
  cluster_arn="$(aws_admin dsql get-cluster --identifier "${CLUSTER_ID}" --query arn --output text)"
  result "TAGS" "info" "$(aws_admin dsql list-tags-for-resource --resource-arn "${cluster_arn}" --query tags --output json | tr -d '\n ')"
  result "CLUSTERS" "info" "$(aws_admin dsql list-clusters --query 'clusters[].identifier' --output text)"
  account="$(aws_admin sts get-caller-identity --query Account --output text)"
  result "BUDGETS" "info" "$(aws_admin budgets describe-budgets --account-id "${account}" --query 'Budgets[].[BudgetName,BudgetLimit.Amount,BudgetLimit.Unit]' --output text 2>&1 | tr '\n' ';')"
  # DSQL-COST-01 condition 5: a management-event trail logs KMS and DbConnectAdmin.
  result "TRAILS" "info" "$(aws_admin cloudtrail describe-trails --query 'trailList[].[Name,IsMultiRegionTrail,HomeRegion]' --output text 2>&1 | tr '\n' ';')"
  result "EVENT-HIST" "info" "DbConnectAdmin (90-day history, free): $(aws_admin cloudtrail lookup-events --lookup-attributes AttributeKey=EventName,AttributeValue=DbConnectAdmin --max-results 5 --query 'Events[].EventTime' --output text 2>&1 | tr '\n' ' ')"
  result "KMS-KEYS" "info" "customer managed keys: $(aws_admin kms list-keys --query 'length(Keys)' --output text 2>&1) (includes AWS managed; 0 billed keys expected in dev)"
  result "IAM-ROLES" "info" "$(aws_admin iam list-roles --path-prefix "${IAM_PATH}" --query 'Roles[].RoleName' --output text)"
}

# ---------------------------------------------------------------- IAM

write_policies() {
  # $1 directory. The reviewed policies, filled with this account and cluster.
  cat > "$1/boundary.json" <<EOF
{
  "Version": "2012-10-17",
  "Statement": [
    {"Sid": "ConnectToTheSujuvastDevClusterOnly", "Effect": "Allow", "Action": "dsql:DbConnect", "Resource": "${CLUSTER_ARN}"},
    {"Sid": "NothingElseEver", "Effect": "Deny", "NotAction": "dsql:DbConnect", "Resource": "*"},
    {"Sid": "NeverTheAdminToken", "Effect": "Deny", "Action": "dsql:DbConnectAdmin", "Resource": "*"}
  ]
}
EOF
  cat > "$1/connect.json" <<EOF
{
  "Version": "2012-10-17",
  "Statement": [
    {"Sid": "ConnectToTheSujuvastDevClusterOnly", "Effect": "Allow", "Action": "dsql:DbConnect", "Resource": "${CLUSTER_ARN}"}
  ]
}
EOF
  cat > "$1/trust.json" <<EOF
{
  "Version": "2012-10-17",
  "Statement": [
    {"Sid": "OwnerRoleOfThisAccountOnly", "Effect": "Allow", "Principal": {"AWS": "${TRUSTED_PRINCIPAL_ARN}"},
     "Action": "sts:AssumeRole", "Condition": {"StringEquals": {"aws:PrincipalAccount": "${ACCOUNT_ID}"}}}
  ]
}
EOF
}

normalized_json() {
  python3 -I -c 'import json, sys; print(json.dumps(json.load(sys.stdin), sort_keys=True))'
}

ensure_role() {
  # $1 role name, $2 policy directory, $3 description
  local error
  if aws_admin iam get-role --role-name "$1" >/dev/null 2>&1; then
    say "role $1 exists: trust, boundary and inline policy are set again"
    aws_admin iam update-assume-role-policy --role-name "$1" --policy-document "file://$2/trust.json"
    aws_admin iam put-role-permissions-boundary --role-name "$1" --permissions-boundary "${BOUNDARY_ARN}"
  else
    error="$(aws_admin iam get-role --role-name "$1" 2>&1 >/dev/null || true)"
    case "${error}" in *NoSuchEntity*) ;; *) fail "cannot read role $1" ;; esac
    aws_admin iam create-role --path "${IAM_PATH}" --role-name "$1" \
      --assume-role-policy-document "file://$2/trust.json" --permissions-boundary "${BOUNDARY_ARN}" \
      --max-session-duration "${ROLE_SESSION_SECONDS}" --description "$3" --tags "${TAGS[@]}" >/dev/null
    say "role $1 created"
  fi
  aws_admin iam put-role-policy --role-name "$1" --policy-name dsql-connect --policy-document "file://$2/connect.json"
  if [ -n "$(aws_admin iam list-attached-role-policies --role-name "$1" --query 'AttachedPolicies[].PolicyArn' --output text)" ]; then
    fail "role $1 has attached managed policies; only the inline dsql-connect is allowed"
  fi
}

ensure_profile() {
  # Workstation only (devtools/dsql_live_smoke.py uses it). No secret is written.
  aws configure set role_arn "$2" --profile "$1"
  aws configure set source_profile "${ADMIN_PROFILE}" --profile "$1"
  aws configure set region "${REGION}" --profile "$1"
  aws configure set duration_seconds "${ROLE_SESSION_SECONDS}" --profile "$1"
}

cmd_bootstrap_iam() {
  resolve_account_and_cluster
  require_trail
  say "account ${ACCOUNT_ID}, cluster ${CLUSTER_ARN}"
  say "trusted principal ${TRUSTED_PRINCIPAL_ARN}"
  say "plan: boundary ${BOUNDARY_ARN}; roles ${RUNTIME_ROLE} and ${MIGRATOR_ROLE}"
  say "      (dsql:DbConnect on this cluster only, DbConnectAdmin denied, 1 h sessions)."
  say "      No access key, no billed resource."
  need_apply

  local work version current wanted role
  work="$(mktemp -d)"
  trap 'rm -rf "${work}"' EXIT
  write_policies "${work}"

  if aws_admin iam get-policy --policy-arn "${BOUNDARY_ARN}" >/dev/null 2>&1; then
    version="$(aws_admin iam get-policy --policy-arn "${BOUNDARY_ARN}" --query Policy.DefaultVersionId --output text)"
    current="$(aws_admin iam get-policy-version --policy-arn "${BOUNDARY_ARN}" --version-id "${version}" --query PolicyVersion.Document --output json | normalized_json)"
    wanted="$(normalized_json < "${work}/boundary.json")"
    if [ "${current}" != "${wanted}" ]; then fail "the boundary policy differs from this script; review it by hand"; fi
    say "boundary exists and matches"
  else
    aws_admin iam create-policy --path "${IAM_PATH}" --policy-name "${BOUNDARY_NAME}" \
      --policy-document "file://${work}/boundary.json" --tags "${TAGS[@]}" >/dev/null
    say "boundary created"
  fi

  ensure_role "${RUNTIME_ROLE}" "${work}" "Sujuvast dev runtime: DbConnect as ${RUNTIME_DB_ROLE}"
  ensure_role "${MIGRATOR_ROLE}" "${work}" "Sujuvast dev migrator: DbConnect as ${MIGRATOR_DB_ROLE}"
  if [ "${CLOUDSHELL}" = "no" ]; then
    ensure_profile "${RUNTIME_PROFILE}" "${RUNTIME_ROLE_ARN}"
    ensure_profile "${MIGRATOR_PROFILE}" "${MIGRATOR_ROLE_ARN}"
  fi

  say "waiting 10 s for IAM propagation"
  sleep 10
  for role in "${RUNTIME_ROLE_ARN}" "${MIGRATOR_ROLE_ARN}"; do
    if aws_admin sts assume-role --role-arn "${role}" --role-session-name dsql-dev-check \
        --duration-seconds 900 --query AssumedRoleUser.Arn --output text >/dev/null 2>&1; then
      result "ASSUME" "PASS" "${role}"
    else
      result "ASSUME" "FAIL" "${role} cannot be assumed by the owner session"
    fi
  done
}

# ---------------------------------------------------------------- database

cmd_bootstrap_db() {
  prepare_database_access
  say "plan on ${ENDPOINT}: roles ${RUNTIME_DB_ROLE} and ${MIGRATOR_DB_ROLE} (LOGIN only),"
  say "      AWS IAM GRANT to ${RUNTIME_ROLE} and ${MIGRATOR_ROLE}, schema ${SMOKE_SCHEMA}"
  say "      (no PUBLIC access), table ${SMOKE_SCHEMA}.smoke_items owned by the migrator,"
  say "      DML only for the runtime. Synthetic data only."
  need_apply

  local admin_token migrator_token role arn count
  admin_token="$(make_token owner admin)"
  for role in "${MIGRATOR_DB_ROLE}" "${RUNTIME_DB_ROLE}"; do
    count="$(run_sql admin "${admin_token}" "SELECT count(*) FROM pg_roles WHERE rolname = '${role}'")"
    if [ "${count}" = "0" ]; then
      run_sql admin "${admin_token}" "CREATE ROLE ${role} WITH LOGIN"
      say "role ${role} created"
    fi
    if [ "${role}" = "${RUNTIME_DB_ROLE}" ]; then arn="${RUNTIME_ROLE_ARN}"; else arn="${MIGRATOR_ROLE_ARN}"; fi
    count="$(run_sql admin "${admin_token}" "SELECT count(*) FROM sys.iam_pg_role_mappings WHERE pg_role_name = '${role}' AND arn <> '${arn}'")"
    if [ "${count}" != "0" ]; then fail "${role} is mapped to another IAM principal; review by hand"; fi
    count="$(run_sql admin "${admin_token}" "SELECT count(*) FROM sys.iam_pg_role_mappings WHERE pg_role_name = '${role}' AND arn = '${arn}'")"
    if [ "${count}" = "0" ]; then
      run_sql admin "${admin_token}" "AWS IAM GRANT ${role} TO '${arn}'"
      say "mapping ${role} -> ${arn} created"
    fi
  done

  run_sql admin "${admin_token}" "CREATE SCHEMA IF NOT EXISTS ${SMOKE_SCHEMA}"
  run_sql admin "${admin_token}" "REVOKE ALL ON SCHEMA ${SMOKE_SCHEMA} FROM PUBLIC"
  run_sql admin "${admin_token}" "GRANT USAGE, CREATE ON SCHEMA ${SMOKE_SCHEMA} TO ${MIGRATOR_DB_ROLE}"
  run_sql admin "${admin_token}" "GRANT USAGE ON SCHEMA ${SMOKE_SCHEMA} TO ${RUNTIME_DB_ROLE}"

  # The table layout belongs to agent B (database layer); A only applies it.
  migrator_token="$(make_token migrator user)"
  run_sql "${MIGRATOR_DB_ROLE}" "${migrator_token}" "CREATE TABLE IF NOT EXISTS ${SMOKE_SCHEMA}.smoke_items (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      run_id uuid NOT NULL,
      organization_id uuid NOT NULL,
      label text NOT NULL CHECK (char_length(label) BETWEEN 1 AND 100),
      version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
      created_at timestamptz NOT NULL DEFAULT now())"
  run_sql "${MIGRATOR_DB_ROLE}" "${migrator_token}" "REVOKE ALL ON ${SMOKE_SCHEMA}.smoke_items FROM PUBLIC"
  run_sql "${MIGRATOR_DB_ROLE}" "${migrator_token}" "GRANT SELECT, INSERT, UPDATE, DELETE ON ${SMOKE_SCHEMA}.smoke_items TO ${RUNTIME_DB_ROLE}"
  migrator_token=""

  say "== verification (admin, catalog)"
  result "ROLE-ATTR" "info" "$(run_sql admin "${admin_token}" "SELECT string_agg(rolname || ':super=' || rolsuper || ',createrole=' || rolcreaterole || ',createdb=' || rolcreatedb || ',bypassrls=' || rolbypassrls, ' ') FROM pg_roles WHERE rolname IN ('${RUNTIME_DB_ROLE}', '${MIGRATOR_DB_ROLE}')")"
  result "MEMBERSHIP" "info" "$(run_sql admin "${admin_token}" "SELECT count(*) FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.member WHERE r.rolname IN ('${RUNTIME_DB_ROLE}', '${MIGRATOR_DB_ROLE}')") memberships (expected 0)"
  result "RT-CREATE" "info" "runtime CREATE on ${SMOKE_SCHEMA}: $(run_sql admin "${admin_token}" "SELECT has_schema_privilege('${RUNTIME_DB_ROLE}', '${SMOKE_SCHEMA}', 'CREATE')") / on public: $(run_sql admin "${admin_token}" "SELECT has_schema_privilege('${RUNTIME_DB_ROLE}', 'public', 'CREATE')") (expected f / f)"
  result "RT-TABLE" "info" "runtime TRUNCATE/REFERENCES/TRIGGER: $(run_sql admin "${admin_token}" "SELECT has_table_privilege('${RUNTIME_DB_ROLE}', '${SMOKE_SCHEMA}.smoke_items', 'TRUNCATE') || '/' || has_table_privilege('${RUNTIME_DB_ROLE}', '${SMOKE_SCHEMA}.smoke_items', 'REFERENCES') || '/' || has_table_privilege('${RUNTIME_DB_ROLE}', '${SMOKE_SCHEMA}.smoke_items', 'TRIGGER')") (expected f/f/f)"
  result "MAPPINGS" "info" "$(run_sql admin "${admin_token}" "SELECT string_agg(pg_role_name || '->' || arn, ' ') FROM sys.iam_pg_role_mappings")"
  admin_token=""
}

cmd_access_checks() {
  prepare_database_access
  say "plan: IAM negative tests, a temporary REVOKE SELECT and a temporary AWS IAM REVOKE"
  say "      of ${RUNTIME_DB_ROLE}; both are restored at the end (also on Ctrl-C)."
  need_apply

  # ADMIN_TOKEN is global on purpose: the EXIT trap below still needs it.
  local runtime_token migrator_token wrong_token outcome
  runtime_token="$(make_token runtime user)"
  outcome="$(try_sql "${RUNTIME_DB_ROLE}" "${runtime_token}" "SELECT 1")"
  if [ "${outcome}" != "OK" ]; then fail "control: the runtime role cannot connect (${outcome})"; fi
  result "CTRL" "PASS" "runtime connects as ${RUNTIME_DB_ROLE}"

  # The runtime role can sign an admin token locally, but IAM must refuse it.
  wrong_token="$(make_token runtime admin)"
  outcome="$(try_sql admin "${wrong_token}" "SELECT 1")"
  if [ "${outcome}" = "OK" ]; then result "IAM-01" "FAIL" "runtime role connected as admin"; else result "IAM-01" "PASS" "runtime role cannot connect as admin"; fi
  outcome="$(try_sql "${MIGRATOR_DB_ROLE}" "${runtime_token}" "SELECT 1")"
  if [ "${outcome}" = "OK" ]; then result "IAM-02" "FAIL" "runtime role connected as ${MIGRATOR_DB_ROLE}"; else result "IAM-02" "PASS" "runtime role cannot use the migrator database role"; fi
  migrator_token="$(make_token migrator user)"
  outcome="$(try_sql "${RUNTIME_DB_ROLE}" "${migrator_token}" "SELECT 1")"
  if [ "${outcome}" = "OK" ]; then result "IAM-03" "FAIL" "migrator role connected as ${RUNTIME_DB_ROLE}"; else result "IAM-03" "PASS" "migrator role cannot use the runtime database role"; fi
  outcome="$(try_sql "${RUNTIME_DB_ROLE}" "${runtime_token}X" "SELECT 1")"
  if [ "${outcome}" = "OK" ]; then result "IAM-04" "FAIL" "a changed token was accepted"; else result "IAM-04" "PASS" "a changed token is refused"; fi
  wrong_token=""
  migrator_token=""

  ADMIN_TOKEN="$(make_token owner admin)"
  restore() {
    run_sql admin "${ADMIN_TOKEN}" "GRANT SELECT ON ${SMOKE_SCHEMA}.smoke_items TO ${RUNTIME_DB_ROLE}" >/dev/null 2>&1 || true
    if [ "$(run_sql admin "${ADMIN_TOKEN}" "SELECT count(*) FROM sys.iam_pg_role_mappings WHERE pg_role_name = '${RUNTIME_DB_ROLE}'" 2>/dev/null)" = "0" ]; then
      run_sql admin "${ADMIN_TOKEN}" "AWS IAM GRANT ${RUNTIME_DB_ROLE} TO '${RUNTIME_ROLE_ARN}'" >/dev/null 2>&1 \
        || say "RESTORE FAILED: run bootstrap-db --apply again"
    fi
  }
  trap restore EXIT INT TERM

  run_sql admin "${ADMIN_TOKEN}" "REVOKE SELECT ON ${SMOKE_SCHEMA}.smoke_items FROM ${RUNTIME_DB_ROLE}"
  outcome="$(try_sql "${RUNTIME_DB_ROLE}" "${runtime_token}" "SELECT count(*) FROM ${SMOKE_SCHEMA}.smoke_items")"
  case "${outcome}" in
    *42501*) result "REVOKE-01" "PASS" "SELECT refused after REVOKE (42501)" ;;
    OK) result "REVOKE-01" "FAIL" "SELECT still allowed after REVOKE" ;;
    *) result "REVOKE-01" "RECORDED" "${outcome}" ;;
  esac
  run_sql admin "${ADMIN_TOKEN}" "GRANT SELECT ON ${SMOKE_SCHEMA}.smoke_items TO ${RUNTIME_DB_ROLE}"

  run_sql admin "${ADMIN_TOKEN}" "AWS IAM REVOKE ${RUNTIME_DB_ROLE} FROM '${RUNTIME_ROLE_ARN}'"
  runtime_token="$(make_token runtime user)"
  outcome="$(try_sql "${RUNTIME_DB_ROLE}" "${runtime_token}" "SELECT 1")"
  if [ "${outcome}" = "OK" ]; then result "REVOKE-02" "FAIL" "new connection allowed after AWS IAM REVOKE"; else result "REVOKE-02" "PASS" "new connection refused after AWS IAM REVOKE"; fi
  run_sql admin "${ADMIN_TOKEN}" "AWS IAM GRANT ${RUNTIME_DB_ROLE} TO '${RUNTIME_ROLE_ARN}'"
  runtime_token="$(make_token runtime user)"
  outcome="$(try_sql "${RUNTIME_DB_ROLE}" "${runtime_token}" "SELECT 1")"
  if [ "${outcome}" = "OK" ]; then result "RESTORED" "PASS" "runtime mapping restored"; else result "RESTORED" "FAIL" "${outcome}"; fi
  say "Open-connection behaviour after a revoke is phase 0 evidence (RV probes); C-15 stays a BLOCKER."
  runtime_token=""
}

# ---------------------------------------------------------------- smoke-sql

expect_refused() {
  # $1 check id, $2 token, $3 statement the runtime role must not run.
  local outcome
  outcome="$(try_sql "${RUNTIME_DB_ROLE}" "$2" "$3")"
  case "${outcome}" in
    OK) result "$1" "FAIL" "the runtime role was allowed" ;;
    *42501*) result "$1" "PASS" "42501" ;;
    *) result "$1" "RECORDED" "refused: ${outcome}" ;;
  esac
}

cmd_smoke_sql() {
  # Synthetic data of one run, removed at the end. The backend's own Python
  # smoke test (devtools/dsql_live_smoke.py) adds OCC and token checks where
  # Python 3.12 and the repository are available.
  prepare_database_access
  local token run_id org_a org_b a1 a2 b1 out expired table
  table="${SMOKE_SCHEMA}.smoke_items"
  run_id="$(cat /proc/sys/kernel/random/uuid)"
  org_a="$(cat /proc/sys/kernel/random/uuid)"
  org_b="$(cat /proc/sys/kernel/random/uuid)"
  SMOKE_TOKEN="$(make_token runtime user)"
  SMOKE_RUN_ID="${run_id}"
  clean_smoke() {
    run_sql "${RUNTIME_DB_ROLE}" "${SMOKE_TOKEN}" "DELETE FROM ${SMOKE_SCHEMA}.smoke_items WHERE run_id = '${SMOKE_RUN_ID}'" >/dev/null 2>&1 || true
  }
  trap clean_smoke EXIT INT TERM
  token="${SMOKE_TOKEN}"

  out="$(run_sql "${RUNTIME_DB_ROLE}" "${token}" "SELECT current_user")"
  if [ "${out}" = "${RUNTIME_DB_ROLE}" ]; then result "CONN-01" "PASS" "user=${out}"; else result "CONN-01" "FAIL" "user=${out}"; fi

  a1="$(run_sql "${RUNTIME_DB_ROLE}" "${token}" "INSERT INTO ${table} (run_id, organization_id, label) VALUES ('${run_id}', '${org_a}', 'smoke-a1') RETURNING id")"
  a2="$(run_sql "${RUNTIME_DB_ROLE}" "${token}" "INSERT INTO ${table} (run_id, organization_id, label) VALUES ('${run_id}', '${org_a}', 'smoke-a2') RETURNING id")"
  b1="$(run_sql "${RUNTIME_DB_ROLE}" "${token}" "INSERT INTO ${table} (run_id, organization_id, label) VALUES ('${run_id}', '${org_b}', 'smoke-b1') RETURNING id")"
  if [ -n "${a1}" ] && [ -n "${a2}" ] && [ -n "${b1}" ]; then result "CRUD-01" "PASS" "inserted=3"; else result "CRUD-01" "FAIL" "insert"; fi

  out="$(run_sql "${RUNTIME_DB_ROLE}" "${token}" "SELECT count(*) FROM ${table} WHERE run_id = '${run_id}' AND organization_id = '${org_a}' AND id <> '${b1}'")"
  if [ "${out}" = "2" ]; then result "ORG-01" "PASS" "organization A sees its 2 rows only"; else result "ORG-01" "FAIL" "count=${out}"; fi

  out="$(run_sql "${RUNTIME_DB_ROLE}" "${token}" "UPDATE ${table} SET label = 'smoke-a1-updated', version = version + 1 WHERE id = '${a1}' AND organization_id = '${org_a}' AND version = 1 RETURNING version")"
  if [ "${out}" = "2" ]; then result "CRUD-02" "PASS" "update with version check"; else result "CRUD-02" "FAIL" "version=${out}"; fi

  out="$(run_sql "${RUNTIME_DB_ROLE}" "${token}" "UPDATE ${table} SET label = 'smoke-cross' WHERE id = '${b1}' AND organization_id = '${org_a}' RETURNING id")"
  out="${out}$(run_sql "${RUNTIME_DB_ROLE}" "${token}" "DELETE FROM ${table} WHERE id = '${b1}' AND organization_id = '${org_a}' RETURNING id")"
  if [ -z "${out}" ] && [ "$(run_sql "${RUNTIME_DB_ROLE}" "${token}" "SELECT label FROM ${table} WHERE id = '${b1}'")" = "smoke-b1" ]; then
    result "ORG-02" "PASS" "a write scoped to another organization changes nothing"
  else
    result "ORG-02" "FAIL" "cross-organization write changed data"
  fi

  out="$(run_sql "${RUNTIME_DB_ROLE}" "${token}" "DELETE FROM ${table} WHERE id = '${a2}' AND organization_id = '${org_a}' RETURNING id")"
  if [ "${out}" = "${a2}" ]; then result "CRUD-03" "PASS" "delete"; else result "CRUD-03" "FAIL" "delete"; fi

  # OCC: two writers on one row. The first session keeps its transaction open
  # while the second commits; DSQL must refuse the later commit with 40001.
  local occ_dir occ_pid first_out second_out version
  occ_dir="$(mktemp -d)"
  {
    printf 'BEGIN;\n'
    printf "UPDATE %s SET version = version + 1 WHERE id = '%s' AND organization_id = '%s' AND version = 2;\n" "${table}" "${a1}" "${org_a}"
    sleep 4
    printf 'COMMIT;\n'
  } | PGPASSWORD="${token}" psql "$(conninfo "${RUNTIME_DB_ROLE}")" "${PSQL_OPTIONS[@]}" >"${occ_dir}/first" 2>&1 &
  occ_pid=$!
  sleep 1
  second_out="$(try_sql "${RUNTIME_DB_ROLE}" "${token}" "UPDATE ${table} SET version = version + 1 WHERE id = '${a1}' AND organization_id = '${org_a}' AND version = 2")"
  wait "${occ_pid}" || true
  first_out="$(tail -1 "${occ_dir}/first" | cut -c1-90)"
  rm -rf "${occ_dir}"
  case "${first_out}" in
    *40001*)
      if [ "${second_out}" = "OK" ]; then
        result "OCC-01" "PASS" "the later commit got 40001"
      else
        result "OCC-01" "FAIL" "second writer: ${second_out}"
      fi
      ;;
    *) result "OCC-01" "FAIL" "first writer: ${first_out:-committed}; second: ${second_out}" ;;
  esac
  # The retry reads the row again and repeats the guarded update once.
  version="$(run_sql "${RUNTIME_DB_ROLE}" "${token}" "SELECT version FROM ${table} WHERE id = '${a1}'")"
  out="$(run_sql "${RUNTIME_DB_ROLE}" "${token}" "UPDATE ${table} SET version = version + 1 WHERE id = '${a1}' AND organization_id = '${org_a}' AND version = ${version} RETURNING version")"
  if [ "${out}" = "$((version + 1))" ]; then result "OCC-02" "PASS" "retry applied once"; else result "OCC-02" "FAIL" "retry version=${out}"; fi

  out="$(try_sql "${RUNTIME_DB_ROLE}" "${token}" "INSERT INTO ${table} (run_id, organization_id, label) VALUES ('${run_id}', '${org_a}', '')")"
  case "${out}" in *23514*) result "CONS-01" "PASS" "23514" ;; *) result "CONS-01" "FAIL" "${out}" ;; esac

  expect_refused "PRIV-01" "${token}" "CREATE TABLE ${SMOKE_SCHEMA}.smoke_forbidden (id integer)"
  expect_refused "PRIV-02" "${token}" "CREATE TABLE public.smoke_forbidden (id integer)"
  expect_refused "PRIV-03" "${token}" "CREATE SCHEMA smoke_forbidden"
  expect_refused "PRIV-04" "${token}" "DROP TABLE ${table}"
  expect_refused "PRIV-05" "${token}" "ALTER TABLE ${table} ADD COLUMN forbidden integer"
  expect_refused "PRIV-06" "${token}" "TRUNCATE ${table}"
  expect_refused "PRIV-07" "${token}" "GRANT SELECT ON ${table} TO PUBLIC"
  expect_refused "PRIV-08" "${token}" "SET ROLE ${MIGRATOR_DB_ROLE}"
  expect_refused "PRIV-09" "${token}" "SET ROLE admin"
  expect_refused "PRIV-10" "${token}" "AWS IAM GRANT ${RUNTIME_DB_ROLE} TO 'arn:aws:iam::000000000000:role/smoke-forbidden'"

  # A token that expired must be refused by the server.
  expired="$(make_token runtime user 1)"
  sleep 5
  out="$(try_sql "${RUNTIME_DB_ROLE}" "${expired}" "SELECT 1")"
  expired=""
  if [ "${out}" = "OK" ]; then result "TOKEN-01" "FAIL" "an expired token was accepted"; else result "TOKEN-01" "PASS" "an expired token is refused"; fi

  clean_smoke
  result "CLEAN-01" "PASS" "rows of run ${run_id} removed"
}

# ---------------------------------------------------------------- dev suite

cmd_dev_suite() {
  check_cluster_id
  say "plan: connect-check, bootstrap-iam, bootstrap-db, access-checks and smoke-sql"
  say "      on ${ENDPOINT}, each as its own process; results (no secret) to \$HOME."
  say "      Every step is idempotent; bootstrap needs a CloudTrail trail (R1)."
  need_apply
  local log step started extra=() failures recorded passes
  log="${HOME}/sujuvast-dsql-results-$(date -u +%Y%m%dT%H%M%SZ).txt"
  started="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  if [ "${CLOUDSHELL}" = "yes" ]; then extra+=(--cloudshell); fi
  for step in connect-check bootstrap-iam bootstrap-db access-checks smoke-sql; do
    say "== ${step}" | tee -a "${log}"
    if ! bash "${BASH_SOURCE[0]}" "${step}" --cluster-id "${CLUSTER_ID}" --apply \
        --root-cert "${ROOT_CERT}" "${extra[@]}" 2>&1 | tee -a "${log}"; then
      say "STOPPED at ${step}; results in ${log}"
      exit 1
    fi
  done
  passes="$(grep -c -E '^[A-Z0-9-]+ +PASS ' "${log}" || true)"
  failures="$(grep -c -E '^[A-Z0-9-]+ +FAIL ' "${log}" || true)"
  recorded="$(grep -c -E '^[A-Z0-9-]+ +RECORDED ' "${log}" || true)"
  say "== summary: PASS=${passes} FAIL=${failures} RECORDED=${recorded}" | tee -a "${log}"
  say "window ${started} .. $(date -u +%Y-%m-%dT%H:%M:%SZ) UTC; results in ${log}" | tee -a "${log}"
  say "In 15 minutes: bash dsql_dev.sh dpu --cluster-id ${CLUSTER_ID} --hours 1"
  if [ "${failures}" != "0" ]; then exit 1; fi
}

# ---------------------------------------------------------------- cost

cmd_dpu() {
  check_cluster_id
  case "${HOURS}" in ''|*[!0-9]*) fail "--hours must be a number" ;; esac
  if [ "${HOURS}" -lt 1 ] || [ "${HOURS}" -gt 72 ]; then fail "--hours must be 1..72"; fi
  local start end
  start="$(date -u -d "${HOURS} hours ago" +%Y-%m-%dT%H:00:00Z)"
  end="$(date -u +%Y-%m-%dT%H:%M:00Z)"
  # GetMetricStatistics is within the CloudWatch free API requests;
  # GetMetricData is not used. Metrics lag a few minutes.
  aws_admin cloudwatch get-metric-statistics --namespace AWS/AuroraDSQL --metric-name TotalDPU \
    --dimensions "Name=ClusterId,Value=${CLUSTER_ID}" --start-time "${start}" --end-time "${end}" \
    --period 3600 --statistics Sum --query 'sort_by(Datapoints,&Timestamp)[].[Timestamp,Sum]' --output text
  result "DPU-SUM" "info" "$(aws_admin cloudwatch get-metric-statistics --namespace AWS/AuroraDSQL --metric-name TotalDPU \
    --dimensions "Name=ClusterId,Value=${CLUSTER_ID}" --start-time "${start}" --end-time "${end}" \
    --period 3600 --statistics Sum --query 'sum(Datapoints[].Sum)' --output text) DPU in ${HOURS} h (free: 100000 DPU/month)"
}

# ---------------------------------------------------------------- rollback

cmd_rollback() {
  prepare_database_access
  say "plan: drop ${SMOKE_SCHEMA}, revoke the IAM mappings, drop ${RUNTIME_DB_ROLE} and ${MIGRATOR_DB_ROLE},"
  say "      delete the two IAM roles and the boundary. The cluster itself is not touched."
  need_apply

  local admin_token role arn left_roles left_mappings left_schema
  admin_token="$(make_token owner admin)"
  run_sql admin "${admin_token}" "DROP TABLE IF EXISTS ${SMOKE_SCHEMA}.smoke_items"
  run_sql admin "${admin_token}" "DROP SCHEMA IF EXISTS ${SMOKE_SCHEMA}"
  for role in "${RUNTIME_DB_ROLE}" "${MIGRATOR_DB_ROLE}"; do
    if [ "${role}" = "${RUNTIME_DB_ROLE}" ]; then arn="${RUNTIME_ROLE_ARN}"; else arn="${MIGRATOR_ROLE_ARN}"; fi
    if [ "$(run_sql admin "${admin_token}" "SELECT count(*) FROM sys.iam_pg_role_mappings WHERE pg_role_name = '${role}' AND arn = '${arn}'")" != "0" ]; then
      run_sql admin "${admin_token}" "AWS IAM REVOKE ${role} FROM '${arn}'"
    fi
    if [ "$(run_sql admin "${admin_token}" "SELECT count(*) FROM pg_roles WHERE rolname = '${role}'")" != "0" ]; then
      run_sql admin "${admin_token}" "DROP ROLE ${role}"
    fi
  done

  # Proof from the catalog: no smoke role, mapping or schema is left, so the
  # names can never serve two purposes once the business baseline creates roles.
  left_roles="$(run_sql admin "${admin_token}" "SELECT count(*) FROM pg_roles WHERE rolname IN ('${RUNTIME_DB_ROLE}', '${MIGRATOR_DB_ROLE}')")"
  left_mappings="$(run_sql admin "${admin_token}" "SELECT count(*) FROM sys.iam_pg_role_mappings WHERE pg_role_name IN ('${RUNTIME_DB_ROLE}', '${MIGRATOR_DB_ROLE}') OR arn IN ('${RUNTIME_ROLE_ARN}', '${MIGRATOR_ROLE_ARN}')")"
  left_schema="$(run_sql admin "${admin_token}" "SELECT count(*) FROM pg_namespace WHERE nspname = '${SMOKE_SCHEMA}'")"
  admin_token=""
  if [ "${left_roles}" != "0" ] || [ "${left_mappings}" != "0" ] || [ "${left_schema}" != "0" ]; then
    fail "rollback incomplete: roles=${left_roles} mappings=${left_mappings} schema=${left_schema}"
  fi
  result "ROLLBACK-DB" "PASS" "no smoke role, mapping or schema left"

  for role in "${RUNTIME_ROLE}" "${MIGRATOR_ROLE}"; do
    if aws_admin iam get-role --role-name "${role}" >/dev/null 2>&1; then
      aws_admin iam delete-role-policy --role-name "${role}" --policy-name dsql-connect 2>/dev/null || true
      aws_admin iam delete-role --role-name "${role}"
      say "role ${role} deleted"
    fi
  done
  if aws_admin iam get-policy --policy-arn "${BOUNDARY_ARN}" >/dev/null 2>&1; then
    aws_admin iam delete-policy --policy-arn "${BOUNDARY_ARN}"
    say "boundary deleted"
  fi
  if [ "${CLOUDSHELL}" = "no" ]; then
    say "Remove [profile ${RUNTIME_PROFILE}] and [profile ${MIGRATOR_PROFILE}] from ~/.aws/config by hand."
  fi
}

# ---------------------------------------------------------------- audit trail

cmd_create_trail() {
  check_cluster_id
  local account bucket trail="sujuvast-management-events" work
  account="$(aws_admin sts get-caller-identity --query Account --output text)"
  bucket="sujuvast-cloudtrail-${account}-${REGION}"
  say "plan: private S3 bucket ${bucket} (public access blocked, SSE-S3, objects expire"
  say "      after 365 days) and a multi-Region trail ${trail}: management events only"
  say "      (KMS events included), no data events, log file validation on."
  say "      Cost: the first copy of management events is free; S3 storage of the logs"
  say "      is a few cents a month at most."
  need_apply
  work="$(mktemp -d)"
  trap 'rm -rf "${work}"' EXIT
  if ! aws_admin s3api head-bucket --bucket "${bucket}" >/dev/null 2>&1; then
    aws_admin s3api create-bucket --bucket "${bucket}" --create-bucket-configuration "LocationConstraint=${REGION}" >/dev/null
  fi
  aws_admin s3api put-public-access-block --bucket "${bucket}" --public-access-block-configuration \
    BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
  aws_admin s3api put-bucket-encryption --bucket "${bucket}" --server-side-encryption-configuration \
    '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'
  aws_admin s3api put-bucket-lifecycle-configuration --bucket "${bucket}" --lifecycle-configuration \
    '{"Rules":[{"ID":"expire-logs","Status":"Enabled","Filter":{},"Expiration":{"Days":365}}]}'
  cat > "${work}/bucket-policy.json" <<POLICY
{
  "Version": "2012-10-17",
  "Statement": [
    {"Sid": "TrailAclCheck", "Effect": "Allow", "Principal": {"Service": "cloudtrail.amazonaws.com"},
     "Action": "s3:GetBucketAcl", "Resource": "arn:aws:s3:::${bucket}",
     "Condition": {"StringEquals": {"aws:SourceArn": "arn:aws:cloudtrail:${REGION}:${account}:trail/${trail}"}}},
    {"Sid": "TrailWrite", "Effect": "Allow", "Principal": {"Service": "cloudtrail.amazonaws.com"},
     "Action": "s3:PutObject", "Resource": "arn:aws:s3:::${bucket}/AWSLogs/${account}/*",
     "Condition": {"StringEquals": {"s3:x-amz-acl": "bucket-owner-full-control",
                                    "aws:SourceArn": "arn:aws:cloudtrail:${REGION}:${account}:trail/${trail}"}}},
    {"Sid": "DenyInsecureTransport", "Effect": "Deny", "Principal": "*", "Action": "s3:*",
     "Resource": ["arn:aws:s3:::${bucket}", "arn:aws:s3:::${bucket}/*"],
     "Condition": {"Bool": {"aws:SecureTransport": "false"}}}
  ]
}
POLICY
  aws_admin s3api put-bucket-policy --bucket "${bucket}" --policy "file://${work}/bucket-policy.json"
  if ! aws_admin cloudtrail get-trail --name "${trail}" >/dev/null 2>&1; then
    aws_admin cloudtrail create-trail --name "${trail}" --s3-bucket-name "${bucket}" \
      --is-multi-region-trail --enable-log-file-validation --tags-list "Key=project,Value=sujuvast" >/dev/null
  fi
  aws_admin cloudtrail start-logging --name "${trail}"
  result "TRAIL" "PASS" "$(aws_admin cloudtrail get-trail-status --name "${trail}" --query IsLogging --output text) logging to ${bucket}"
}

# ---------------------------------------------------------------- network

cmd_diagnose_network() {
  check_cluster_id
  local ipv4 endpoint_443 endpoint_5432 control_443="SKIPPED" control_5432="SKIPPED"
  ipv4="$(getent ahostsv4 "${ENDPOINT}" | awk '{print $1}' | sort -u | tr '\n' ' ' || true)"
  result "DNS-A" "info" "${ipv4:-none}"
  endpoint_443="$(tcp_probe "${ENDPOINT}" 443)"
  endpoint_5432="$(tcp_probe "${ENDPOINT}" 5432)"
  result "EP-443" "${endpoint_443}" "${ENDPOINT}:443"
  result "EP-5432" "${endpoint_5432}" "${ENDPOINT}:5432"
  if [ "${THIRD_PARTY}" = "yes" ]; then
    # portquiz.net answers on every TCP port; only a TCP handshake is sent.
    control_443="$(tcp_probe portquiz.net 443)"
    control_5432="$(tcp_probe portquiz.net 5432)"
    result "CTRL-443" "${control_443}" "portquiz.net:443"
    result "CTRL-5432" "${control_5432}" "portquiz.net:5432"
  fi
  if [ "${endpoint_5432}" = "OPEN" ]; then
    say "Port 5432 is reachable from here: run connect-check."
  elif [ "${control_5432}" = "CLOSED" ] && [ "${control_443}" = "OPEN" ]; then
    say "ROOT CAUSE: outgoing TCP 5432 is blocked on this network for every destination"
    say "(router, ISP or local firewall); not AWS. Run the cloud tests in AWS CloudShell."
  elif [ "${control_5432}" = "OPEN" ]; then
    say "Endpoint-specific: other hosts answer on 5432; check CL-POLICY of inventory."
  else
    say "Inconclusive."
  fi
}

# ---------------------------------------------------------------- main

parse_arguments "$@"
case "${COMMAND}" in
  connect-check) cmd_connect_check ;;
  inventory) cmd_inventory ;;
  bootstrap-iam) cmd_bootstrap_iam ;;
  bootstrap-db) cmd_bootstrap_db ;;
  access-checks) cmd_access_checks ;;
  smoke-sql) cmd_smoke_sql ;;
  dev-suite) cmd_dev_suite ;;
  dpu) cmd_dpu ;;
  rollback) cmd_rollback ;;
  create-trail) cmd_create_trail ;;
  diagnose-network) cmd_diagnose_network ;;
  root-cert) cmd_root_cert ;;
  *) usage ;;
esac
