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
#   live04-probes      agent B's DSQL-LIVE-04 driver probes (timeouts, read only, catalog, DDL, OCC) (--apply)
#   dev-suite          all of connect-check .. live04-probes in one run, results to a file (--apply)
#   after-run          15 min after a run: DPU and the CloudTrail event history of the run (--since)
#   phase0-iam         the three phase 0 probe roles under /dsql-phase0/ (C-15, P1C/P5) (--apply)
#   phase0-iam-remove  P7: catalog proof, then delete the three phase 0 roles (--apply)
#   phase0-env         CloudShell bundle: Python 3.12 venv from the hash-pinned requirements
#   phase0-run         run_probes.py --cloudshell with this cluster and the phase 0 roles;
#                      --account ID (typed by the owner), then -- and the run_probes options
#   dpu-window         TotalDPU sum of one UTC window (--since, --until), for record-calibration
#   state-check        read-only: mappings, owner and privileges that access-checks relies on
#   bootstrap-ci       DSQL-AUTO-01: GitHub OIDC provider and one exact trust statement on
#                      the runtime role for the branch dsql-ci/run (--apply)
#   bootstrap-ci-remove  the runtime role trusts the owner only again; the meter role goes (--apply)
#
# --event-history-only  agent C E1-E6: without a trail, synthetic live_smoke work may run
#                       with the 90-day CloudTrail event history as the only audit.
#                       Never for a baseline, real data, staging or production.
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
# DSQL-AUTO-01: the only GitHub workflow subject the runtime role may trust.
# Exact values, never wildcards (agent C R3). Not options: a run cannot widen them.
CI_OIDC_HOST="token.actions.githubusercontent.com"
CI_AUDIENCE="sts.amazonaws.com"
CI_SUBJECT="repo:valtteri-cybersecurity/CareLog:ref:refs/heads/dsql-ci/run"
# DSQL-AUTO-01R item 3: a separate role that only reads the TotalDPU metric for
# the gate of the workflow; the runtime role and its boundary stay DbConnect only.
METER_ROLE="sujuvast-dev-dsql-ci-meter"
METER_BOUNDARY_NAME="sujuvast-dev-dsql-meter-boundary"
MIGRATOR_ROLE="sujuvast-dev-dsql-migrator"
# Phase 0 probe roles (docs/dsql/phase0): run_probes.py accepts only this path.
PHASE0_IAM_PATH="/dsql-phase0/"
PHASE0_ROLES=(runtime-a runtime-b owner-probe)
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

# Temporary policy directory. Global on purpose: an EXIT trap runs after the
# function that made it has returned, when its local variables are gone.
WORK_DIR=""
COMMAND=""
CLUSTER_ID="${SUJUVAST_DSQL_CLUSTER_ID:-}"
APPLY="no"
HOURS="24"
THIRD_PARTY="yes"
CLOUDSHELL="no"
if [ "${AWS_EXECUTION_ENV:-}" = "CloudShell" ]; then CLOUDSHELL="yes"; fi

say() { printf '%s\n' "$*"; }
fail() { printf 'STOP: %s\n' "$*" >&2; exit 2; }
CHECK_FAILED=0
result() {
  case "$2" in FAIL|ERROR|SKIPPED|BLOCKED) CHECK_FAILED=1 ;; esac
  printf '%-11s %-8s %s\n' "$1" "$2" "$3"
}

usage() {
  awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "${BASH_SOURCE[0]}"
  exit 2
}

parse_arguments() {
  if [ "$#" -lt 1 ]; then usage; fi
  COMMAND="$1"
  shift
  # Never taken from the environment: only the explicit flag changes them (E4).
  AUDIT_MODE="trail"
  SINCE=""
  UNTIL=""
  CONFIRM_ACCOUNT=""
  FROM_STEP=""
  PASS_ARGS=()
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --cluster-id) CLUSTER_ID="${2:-}"; shift 2 ;;
      --apply) APPLY="yes"; shift ;;
      --root-cert) ROOT_CERT="${2:-}"; shift 2 ;;
      --hours) HOURS="${2:-}"; shift 2 ;;
      --no-third-party) THIRD_PARTY="no"; shift ;;
      --cloudshell) CLOUDSHELL="yes"; shift ;;
      --event-history-only) AUDIT_MODE="event-history"; shift ;;
      --since) SINCE="${2:-}"; shift 2 ;;
      --until) UNTIL="${2:-}"; shift 2 ;;
      --account) CONFIRM_ACCOUNT="${2:-}"; shift 2 ;;
      --from) FROM_STEP="${2:-}"; shift 2 ;;
      --) shift; PASS_ARGS=("$@"); break ;;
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

bool_list() {
  # FIX-03: a boolean column prints as t or f, but a boolean joined with ||
  # becomes the text true or false. Prints the slash-separated list as t/f, or
  # "invalid" for an empty, unknown or malformed value (fail-closed).
  local raw="${1// /}" item out="" separator=""
  local -a items=()
  case "$1" in *$'\n'*|*$'\r'*) echo invalid; return 0 ;; esac
  if [ -z "${raw}" ]; then echo "invalid"; return 0; fi
  IFS='/' read -r -a items <<< "${raw}"
  for item in "${items[@]}"; do
    case "${item}" in
      t|true) out="${out}${separator}t" ;;
      f|false) out="${out}${separator}f" ;;
      *) echo "invalid"; return 0 ;;
    esac
    separator="/"
  done
  case "${raw}" in */) echo "invalid"; return 0 ;; esac
  echo "${out}"
}

tt01_verdict() {
  # Agent C M2: $1 the SET outcome (OK or the refusal), $2 the membership
  # answer ("t", "f", ... or "refused: <SQLSTATE>"). Both conditions are judged
  # apart; a refusal text never satisfies the membership condition.
  local set_refused="no" member_ok="no"
  case "$1" in "ERROR:  42501"|"ERROR:  42704") set_refused="yes" ;; esac
  if [ "$(bool_list "$2")" = "f" ]; then member_ok="yes"; fi
  case "$2" in "refused: ERROR:  42704") member_ok="yes" ;; esac
  if [ "${set_refused}" = "yes" ] && [ "${member_ok}" = "yes" ]; then echo "PASS"; else echo "FAIL"; fi
}

dg01_verdict() {
  # B-DG-01: each of the five inserts is judged on its own field.
  local status="PASS"
  if [ "$1" != "OK" ]; then status="RECORDED"; fi
  case "$2" in "ERROR:  23505") ;; *) status="RECORDED" ;; esac
  case "$3" in "ERROR:  23514") ;; *) status="RECORDED" ;; esac
  case "$4" in "ERROR:  22023") ;; *) status="RECORDED" ;; esac
  case "$5" in "ERROR:  23514") ;; *) status="RECORDED" ;; esac
  echo "${status}"
}

remove_work_dir() {
  if [ -n "${WORK_DIR}" ]; then
    rm -rf "${WORK_DIR}"
    WORK_DIR=""
  fi
}

need_apply() {
  if [ "${APPLY}" != "yes" ]; then
    say "DRY RUN: nothing was changed. Run again with --apply to make the changes above."
    exit 0
  fi
}

aws_admin() {
  aws_admin_in "${REGION}" "$@"
}

aws_admin_in() {
  # $1 Region; IAM events are recorded in us-east-1.
  local region="$1"
  shift
  if [ -n "${ADMIN_PROFILE}" ]; then
    aws --profile "${ADMIN_PROFILE}" --region "${region}" "$@"
  else
    aws --region "${region}" "$@"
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
  local fingerprint download directory
  case "${ROOT_CERT}" in *[!a-zA-Z0-9._/-]*) fail "unsafe certificate path" ;; /*) ;; *) fail "--root-cert must be an absolute path" ;; esac
  directory="$(dirname "${ROOT_CERT}")"
  mkdir -p "${directory}"
  if [ "$(realpath -m "${ROOT_CERT}")" != "${ROOT_CERT}" ] || [ -L "${ROOT_CERT}" ]; then fail "unsafe certificate link"; fi
  if [ ! -e "${ROOT_CERT}" ]; then
    download="$(mktemp "${directory}/.root.XXXXXXXX")"
    if ! curl -fsS --proto '=https' --tlsv1.2 --max-time 30 -o "${download}" "${ROOT_CERT_URL}" ||
       ! ln -T "${download}" "${ROOT_CERT}"; then
      rm -f "${download}"
      fail "root certificate download failed"
    fi
    rm -f "${download}"
  fi
  if [ ! -f "${ROOT_CERT}" ] || [ ! -O "${ROOT_CERT}" ]; then fail "unsafe certificate file"; fi
  [ -z "$(find "${ROOT_CERT}" -perm /022 -print)" ] || fail "writable root certificate"
  fingerprint="$(openssl x509 -in "${ROOT_CERT}" -noout -fingerprint -sha256 | cut -d= -f2)"
  if [ "${fingerprint}" != "${ROOT_CERT_SHA256}" ]; then
    fail "the root certificate fingerprint does not match"
  fi
  openssl x509 -in "${ROOT_CERT}" -outform PEM | cmp -s - "${ROOT_CERT}" || fail "unexpected certificate bundle"
}

cmd_root_cert() {
  ensure_root_cert
  result "ROOT-CERT" "PASS" "${ROOT_CERT} (Amazon Root CA 1, SHA-256 checked)"
}

tls_checks() {
  # TLS of the PostgreSQL port: the chain must end in Amazon Root CA 1 and the
  # certificate must name the endpoint; a wrong name must be refused.
  local output
  if ! output="$(timeout 15 openssl s_client -starttls postgres -connect "${ENDPOINT}:5432" \
    -servername "${ENDPOINT}" -verify_hostname "${ENDPOINT}" -CAfile "${ROOT_CERT}" \
    -verify_return_error -brief </dev/null 2>&1)" || ! grep -Fxq 'Verification: OK' <<< "${output}"; then
    result TLS-01 FAIL "TLS verification failed"
    fail "TLS verification failed; nothing is sent to the server"
  fi
  result TLS-01 PASS "$(grep 'Protocol version' <<< "${output}" | head -1)"
  local status=0
  output="$(timeout 15 openssl s_client -starttls postgres -connect "${ENDPOINT}:5432" \
    -servername "${ENDPOINT}" -verify_hostname "wrong.${ENDPOINT}" -CAfile "${ROOT_CERT}" \
    -verify_return_error -brief </dev/null 2>&1)" || status=$?
  if [ "${status}" != 1 ] || ! grep -Fq 'num=62:hostname mismatch' <<< "${output}"; then
    result TLS-HOST FAIL "host name mismatch not proved"
    fail "inconclusive TLS negative control"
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

safe_sql_error() {
  case "$1" in
    "ERROR:  "[0-9A-Z][0-9A-Z][0-9A-Z][0-9A-Z][0-9A-Z]) printf '%s' "$1" ;;
    *) printf 'unclassified failure' ;;
  esac
}

try_sql() {
  # Like run_sql, but prints OK or the last line of the refusal (SQLSTATE).
  local output
  if output="$(PGPASSWORD="$2" psql "$(conninfo "$1")" "${PSQL_OPTIONS[@]}" -c "$3" 2>&1)"; then
    echo "OK"
  else
    safe_sql_error "${output}"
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
    --query 'trailList[?IsMultiRegionTrail && LogFileValidationEnabled].TrailARN' --output text)"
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
  if trail_ready >/dev/null; then return 0; fi
  if [ "${AUDIT_MODE}" = "event-history" ]; then
    # Agent C E1-E6: synthetic live_smoke data only, the run window is checked
    # afterwards with after-run (E2, E3).
    say "AUDIT: event history only (synthetic)"
    return 0
  fi
  fail "no logging multi-Region management-event trail: run create-trail (owner approval) first, or --event-history-only for synthetic data (agent C E1-E6)"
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
    result "SQL-01" "FAIL" "$(safe_sql_error "${output}")"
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
  # $1 role name, $2 policy directory, $3 description, $4 IAM path (default IAM_PATH)
  local error role_path="${4:-${IAM_PATH}}"
  if aws_admin iam get-role --role-name "$1" >/dev/null 2>&1; then
    say "role $1 exists: trust, boundary and inline policy are set again"
    aws_admin iam update-assume-role-policy --role-name "$1" --policy-document "file://$2/trust.json"
    aws_admin iam put-role-permissions-boundary --role-name "$1" --permissions-boundary "${BOUNDARY_ARN}"
  else
    error="$(aws_admin iam get-role --role-name "$1" 2>&1 >/dev/null || true)"
    case "${error}" in *NoSuchEntity*) ;; *) fail "cannot read role $1" ;; esac
    aws_admin iam create-role --path "${role_path}" --role-name "$1" \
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

  local version current wanted role
  WORK_DIR="$(mktemp -d)"
  trap remove_work_dir EXIT
  write_policies "${WORK_DIR}"

  if aws_admin iam get-policy --policy-arn "${BOUNDARY_ARN}" >/dev/null 2>&1; then
    version="$(aws_admin iam get-policy --policy-arn "${BOUNDARY_ARN}" --query Policy.DefaultVersionId --output text)"
    current="$(aws_admin iam get-policy-version --policy-arn "${BOUNDARY_ARN}" --version-id "${version}" --query PolicyVersion.Document --output json | normalized_json)"
    wanted="$(normalized_json < "${WORK_DIR}/boundary.json")"
    if [ "${current}" != "${wanted}" ]; then fail "the boundary policy differs from this script; review it by hand"; fi
    say "boundary exists and matches"
  else
    aws_admin iam create-policy --path "${IAM_PATH}" --policy-name "${BOUNDARY_NAME}" \
      --policy-document "file://${WORK_DIR}/boundary.json" --tags "${TAGS[@]}" >/dev/null
    say "boundary created"
  fi

  ensure_role "${RUNTIME_ROLE}" "${WORK_DIR}" "Sujuvast dev runtime: DbConnect as ${RUNTIME_DB_ROLE}"
  ensure_role "${MIGRATOR_ROLE}" "${WORK_DIR}" "Sujuvast dev migrator: DbConnect as ${MIGRATOR_DB_ROLE}"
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
  # Agent C CT-02: the real columns of the mapping view, before they are used.
  result "CT-02a" "RECORDED" "$(run_sql admin "${admin_token}" "SELECT string_agg(column_name, ',' ORDER BY ordinal_position) FROM information_schema.columns WHERE table_schema = 'sys' AND table_name = 'iam_pg_role_mappings'")"
  # Agent C NI-01: is NOINHERIT accepted?
  local ni_out ni_inherit="" probe_role
  probe_role="c_probe_ni_$(probe_suffix)"
  ni_out="$(try_sql admin "${admin_token}" "CREATE ROLE ${probe_role} WITH LOGIN NOINHERIT")"
  if [ "${ni_out}" = OK ]; then
    ni_inherit="$(run_sql admin "${admin_token}" "SELECT rolinherit FROM pg_roles WHERE rolname = '${probe_role}'")"
    run_sql admin "${admin_token}" "DROP ROLE ${probe_role}"
    [ "$(run_sql admin "${admin_token}" "SELECT count(*) FROM pg_roles WHERE rolname = '${probe_role}'")" = 0 ] || fail "probe role cleanup failed"
  fi
  if [ "${ni_out}" = "OK" ] && [ "$(bool_list "${ni_inherit}")" = "f" ]; then
    result "NI-01" "PASS" "NOINHERIT accepted, rolinherit=f"
  else
    result "NI-01" "RECORDED" "create: ${ni_out}; rolinherit=${ni_inherit:-none}"
  fi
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

# ---------------------------------------------------------------- state-check

state_check_report() {
  # $1 admin token. Read-only catalog queries; prints the facts and returns 1
  # when the state differs from what bootstrap-db made.
  local token="$1" mappings owner privileges schema_create status=0
  mappings="$(run_sql admin "${token}" "SELECT count(*), count(*) FILTER (WHERE pg_role_name = '${RUNTIME_DB_ROLE}' AND arn = '${RUNTIME_ROLE_ARN}'), count(*) FILTER (WHERE pg_role_name = '${MIGRATOR_DB_ROLE}' AND arn = '${MIGRATOR_ROLE_ARN}') FROM sys.iam_pg_role_mappings WHERE (pg_role_name IN ('${RUNTIME_DB_ROLE}', '${MIGRATOR_DB_ROLE}') OR arn IN ('${RUNTIME_ROLE_ARN}', '${MIGRATOR_ROLE_ARN}'))")" || return 1
  owner="$(run_sql admin "${token}" "SELECT pg_get_userbyid(c.relowner) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = '${SMOKE_SCHEMA}' AND c.relname = 'smoke_items'")"
  privileges="$(run_sql admin "${token}" "SELECT has_table_privilege('${RUNTIME_DB_ROLE}', '${SMOKE_SCHEMA}.smoke_items', 'SELECT') || '/' || has_table_privilege('${RUNTIME_DB_ROLE}', '${SMOKE_SCHEMA}.smoke_items', 'INSERT') || '/' || has_table_privilege('${RUNTIME_DB_ROLE}', '${SMOKE_SCHEMA}.smoke_items', 'UPDATE') || '/' || has_table_privilege('${RUNTIME_DB_ROLE}', '${SMOKE_SCHEMA}.smoke_items', 'DELETE') || '/' || has_table_privilege('${RUNTIME_DB_ROLE}', '${SMOKE_SCHEMA}.smoke_items', 'TRUNCATE')")"
  # Agent B: the migrator needs CREATE on the schema (live04 B-DDL, B-DG); the runtime never.
  schema_create="$(run_sql admin "${token}" "SELECT has_schema_privilege('${MIGRATOR_DB_ROLE}', '${SMOKE_SCHEMA}', 'CREATE') || '/' || has_schema_privilege('${RUNTIME_DB_ROLE}', '${SMOKE_SCHEMA}', 'CREATE')")"
  if [ "${mappings}" = "2|1|1" ]; then result "STATE-MAP" "PASS" "both IAM mappings present"; else result "STATE-MAP" "FAIL" "missing, duplicate or unexpected IAM mapping"; status=1; fi
  if [ "${owner}" = "${MIGRATOR_DB_ROLE}" ]; then result "STATE-OWNER" "PASS" "smoke_items owned by ${owner}"; else result "STATE-OWNER" "FAIL" "owner=${owner:-none}"; status=1; fi
  if [ "$(bool_list "${privileges}")" = "t/t/t/t/f" ]; then result "STATE-PRIV" "PASS" "runtime S/I/U/D/T=${privileges}"; else result "STATE-PRIV" "FAIL" "runtime S/I/U/D/T=${privileges} (expected t/t/t/t/f)"; status=1; fi
  if [ "$(bool_list "${schema_create}")" = "t/f" ]; then result "STATE-SCHEMA" "PASS" "CREATE on ${SMOKE_SCHEMA}: migrator/runtime=${schema_create}"; else result "STATE-SCHEMA" "FAIL" "CREATE on ${SMOKE_SCHEMA}: migrator/runtime=${schema_create} (expected t/f)"; status=1; fi
  return "${status}"
}

cmd_state_check() {
  # Read-only: proves what access-checks needs and what its restore must leave.
  prepare_database_access
  local token
  token="$(make_token owner admin)"
  if ! state_check_report "${token}"; then
    token=""
    fail "the database state differs from bootstrap-db: run bootstrap-db --apply (idempotent) and check again"
  fi
  token=""
}

# ---------------------------------------------------------------- access checks
probe_suffix() {
  local value
  value="$(cat /proc/sys/kernel/random/uuid)" || return 1
  value="${value//-/}"
  case "${value}" in *[!0-9a-f]*) return 1 ;; esac
  [ "${#value}" = 32 ] || return 1
  printf '%s' "${value}"
}

drop_fixture() {
  run_sql "${MIGRATOR_DB_ROLE}" "$2" "DROP TABLE IF EXISTS $1" >/dev/null || return 1
  [ "$(run_sql "${MIGRATOR_DB_ROLE}" "$2" "SELECT count(*) FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='${SMOKE_SCHEMA}' AND c.relname='${1#*.}'")" = 0 ]
}

auth_refusal() {
  local answer
  if answer="$(PGPASSWORD="$3" psql "$(conninfo "$2")" "${PSQL_OPTIONS[@]}" -c "SELECT 1" 2>&1)"; then
    result "$1" FAIL "unexpected authentication success"
    return 1
  fi
  case "${answer}" in *$'\n'*) result "$1" FAIL "ambiguous refusal"; return 1 ;; esac
  case "${answer}" in
    *"FATAL:  28000"|*"FATAL:  28P01"|*"FATAL:  IAM authentication failed for user "*) result "$1" PASS "authentication refused" ;;
    *) result "$1" FAIL "authentication refusal not proven"; return 1 ;;
  esac
}

cmd_access_checks() {
  prepare_database_access
  say "plan: authenticated controls and disposable table privilege checks only"
  need_apply
  local runtime_token migrator_token wrong_token outcome
  runtime_token="$(make_token runtime user)"
  outcome="$(try_sql "${RUNTIME_DB_ROLE}" "${runtime_token}" "SELECT 1")"
  if [ "${outcome}" != "OK" ]; then fail "control: the runtime role cannot connect (${outcome})"; fi
  result "CTRL" "PASS" "runtime connects as ${RUNTIME_DB_ROLE}"

  migrator_token="$(make_token migrator user)"
  [ "$(run_sql "${MIGRATOR_DB_ROLE}" "${migrator_token}" "SELECT 1")" = 1 ] || fail "migrator control failed"
  wrong_token="$(make_token runtime admin)"
  auth_refusal IAM-01 admin "${wrong_token}"
  auth_refusal IAM-02 "${MIGRATOR_DB_ROLE}" "${runtime_token}"
  auth_refusal IAM-03 "${RUNTIME_DB_ROLE}" "${migrator_token}"
  auth_refusal IAM-04 "${RUNTIME_DB_ROLE}" "${runtime_token}X"

  ADMIN_TOKEN="$(make_token owner admin)"
  # FIX-02: table privileges are granted and revoked by the table owner (the
  # migrator); the DSQL admin is not a superuser and gets 42501 on them.
  # Both tokens are global on purpose: the EXIT trap below still needs them.
  OWNER_TOKEN="$(make_token migrator user)"
  local before
  if ! before="$(state_check_report "${ADMIN_TOKEN}")"; then
    say "${before}"
    fail "the state before the access checks differs from bootstrap-db: run bootstrap-db --apply"
  fi
  PROBE_TABLE="${SMOKE_SCHEMA}.access_$(probe_suffix)"
  run_sql "${MIGRATOR_DB_ROLE}" "${OWNER_TOKEN}" "CREATE TABLE ${PROBE_TABLE} (id int PRIMARY KEY)"
  # shellcheck disable=SC2317  # invoked by trap
  restore() {
    local status=$?
    trap - EXIT INT TERM
    if ! drop_fixture "${PROBE_TABLE}" "${OWNER_TOKEN}" || ! state_check_report "${ADMIN_TOKEN}" >/dev/null; then
      result RESTORE FAIL "cleanup or original state not proven"
      exit 1
    fi
    if [ "${status}" != 0 ] || [ "${CHECK_FAILED}" != 0 ]; then result RESTORE FAIL "access checks incomplete"; exit 1; fi
    result RESTORE PASS "disposable table removed and original state verified"
  }
  trap restore EXIT
  trap 'exit 1' INT TERM
  run_sql "${MIGRATOR_DB_ROLE}" "${OWNER_TOKEN}" "GRANT SELECT ON ${PROBE_TABLE} TO ${RUNTIME_DB_ROLE}"
  [ "$(run_sql "${RUNTIME_DB_ROLE}" "${runtime_token}" "SELECT count(*) FROM ${PROBE_TABLE}")" = 0 ] || fail "missing SELECT control"
  run_sql "${MIGRATOR_DB_ROLE}" "${OWNER_TOKEN}" "REVOKE SELECT ON ${PROBE_TABLE} FROM ${RUNTIME_DB_ROLE}"
  expect_refused REVOKE-01 "${runtime_token}" "SELECT count(*) FROM ${PROBE_TABLE}"
  say "IAM mapping revocation not tested. Requires isolated identities and separate approval."
  runtime_token=""
}

# ---------------------------------------------------------------- smoke-sql

expect_refused() {
  # $1 check id, $2 token, $3 statement the runtime role must not run.
  local outcome
  outcome="$(try_sql "${RUNTIME_DB_ROLE}" "$2" "$3")"
  case "${outcome}" in
    OK) result "$1" "FAIL" "the runtime role was allowed" ;;
    "ERROR:  42501") result "$1" "PASS" "42501" ;;
    *) result "$1" "FAIL" "privilege refusal not proven" ;;
  esac
}

clean_rows() {
  run_sql "${RUNTIME_DB_ROLE}" "$1" "DELETE FROM ${SMOKE_SCHEMA}.smoke_items WHERE run_id = '$2'" >/dev/null || return 1
  [ "$(run_sql "${RUNTIME_DB_ROLE}" "$1" "SELECT count(*) FROM ${SMOKE_SCHEMA}.smoke_items WHERE run_id = '$2'")" = 0 ]
}

cmd_smoke_sql() {
  # Synthetic data of one run, removed at the end. The backend's own Python
  # smoke test (devtools/dsql_live_smoke.py) adds OCC and token checks where
  # Python 3.12 and the repository are available.
  prepare_database_access
  need_apply
  local token run_id org_a org_b a1 a2 b1 out expired table
  table="${SMOKE_SCHEMA}.smoke_items"
  run_id="$(cat /proc/sys/kernel/random/uuid)"
  org_a="$(cat /proc/sys/kernel/random/uuid)"
  org_b="$(cat /proc/sys/kernel/random/uuid)"
  SMOKE_TOKEN="$(make_token runtime user)"
  SMOKE_RUN_ID="${run_id}"
  SMOKE_OWNER="$(make_token migrator user)"
  SMOKE_FIXTURE="${SMOKE_SCHEMA}.denied_$(probe_suffix)"
  run_sql "${MIGRATOR_DB_ROLE}" "${SMOKE_OWNER}" "CREATE TABLE ${SMOKE_FIXTURE} (id int PRIMARY KEY)"
  # shellcheck disable=SC2317  # invoked by trap
  clean_smoke() {
    local status=$? failed=0
    trap - EXIT INT TERM
    clean_rows "${SMOKE_TOKEN}" "${SMOKE_RUN_ID}" || failed=1
    drop_fixture "${SMOKE_FIXTURE}" "${SMOKE_OWNER}" || failed=1
    if [ "${failed}" != 0 ]; then result CLEAN-01 FAIL "cleanup not confirmed"; exit 1; fi
    result CLEAN-01 PASS "run rows and disposable table absent"
    exit "${status}"
  }
  trap clean_smoke EXIT
  trap 'exit 1' INT TERM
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
  local version
  out="$(race "${RUNTIME_DB_ROLE}" "${token}" \
    "BEGIN; UPDATE ${table} SET version=version+1 WHERE id='${a1}' AND version=2 RETURNING version;" \
    "BEGIN; UPDATE ${table} SET version=version+1 WHERE id='${a1}' AND version=2 RETURNING version; COMMIT; \\echo fast-committed" \
    "COMMIT;")"
  case "${out}" in
    *slow-commit*40001*fast=*fast-committed*) result OCC-01 PASS "later commit refused" ;;
    *) fail "conflict not proven" ;;
  esac
  # The retry reads the row again and repeats the guarded update once.
  version="$(run_sql "${RUNTIME_DB_ROLE}" "${token}" "SELECT version FROM ${table} WHERE id = '${a1}'")"
  out="$(run_sql "${RUNTIME_DB_ROLE}" "${token}" "UPDATE ${table} SET version = version + 1 WHERE id = '${a1}' AND organization_id = '${org_a}' AND version = ${version} RETURNING version")"
  if [ "${version}" = 3 ] && [ "${out}" = 4 ]; then result "OCC-02" "PASS" "retry applied once"; else result "OCC-02" "FAIL" "retry version=${out}"; fi

  out="$(try_sql "${RUNTIME_DB_ROLE}" "${token}" "INSERT INTO ${table} (run_id, organization_id, label) VALUES ('${run_id}', '${org_a}', '')")"
  case "${out}" in "ERROR:  23514") result "CONS-01" "PASS" "23514" ;; *) result "CONS-01" "FAIL" "${out}" ;; esac

  # No destructive operation targets the shared fixture or any IAM mapping.
  expect_refused PRIV-05 "${token}" "ALTER TABLE ${SMOKE_FIXTURE} ADD COLUMN forbidden integer"
  expect_refused PRIV-06 "${token}" "TRUNCATE ${SMOKE_FIXTURE}"
  expect_refused PRIV-07 "${token}" "GRANT SELECT ON ${SMOKE_FIXTURE} TO ${RUNTIME_DB_ROLE}"
  expect_refused PRIV-04 "${token}" "DROP TABLE ${SMOKE_FIXTURE}"
  expect_refused PRIV-08 "${token}" "SET ROLE ${MIGRATOR_DB_ROLE}"
  expect_refused PRIV-09 "${token}" "SET ROLE admin"
  out="$(run_sql "${RUNTIME_DB_ROLE}" "${token}" "SELECT has_schema_privilege('${SMOKE_SCHEMA}', 'CREATE') OR has_schema_privilege('public', 'CREATE') OR has_database_privilege(current_database(), 'CREATE')")"
  [ "${out}" = f ] || fail "unexpected CREATE privilege"
  result PRIV-CREATE PASS "no schema or database CREATE"
  expired="$(make_token runtime user 15)"
  [ "$(run_sql "${RUNTIME_DB_ROLE}" "${expired}" "SELECT 1")" = 1 ] || fail "initial token control"
  sleep 20
  auth_refusal TOKEN-01 "${RUNTIME_DB_ROLE}" "${expired}"
  token="$(make_token runtime user)"
  [ "$(run_sql "${RUNTIME_DB_ROLE}" "${token}" "SELECT 1")" = 1 ] || fail "fresh token control"
  expired=""
  say "Fixture scope only. Application isolation not established."
}

# ---------------------------------------------------------------- DSQL-LIVE-04 probes

session_sql() {
  # $1 database user, $2 token; a SQL script on stdin runs in one session and
  # does not stop at an error. Prints the output on one line (values, \echo
  # markers and SQLSTATEs only).
  PGPASSWORD="$2" psql "$(conninfo "$1")" -X -q -A -t -v ON_ERROR_STOP=0 -v VERBOSITY=sqlstate 2>&1 \
    | tr '\n' '|' | cut -c1-220
}

race() {
  # Start the second transaction only after the first server acknowledged
  # all statements before COMMIT. Never infer readiness from elapsed time.
  local fast line pid input output ready=no transcript=""
  coproc SLOW { PGPASSWORD="$2" timeout 60s stdbuf -oL psql "$(conninfo "$1")" "${PSQL_OPTIONS[@]}" 2>&1; }
  pid="${SLOW_PID}"
  exec {input}>&"${SLOW[1]}" {output}<&"${SLOW[0]}"
  printf '%s\n' "$3" '\echo ready' >&"${input}"
  while read -r -t 25 line <&"${output}"; do
    if [ "${line}" = ready ]; then ready=yes; break; fi
  done
  if [ "${ready}" != yes ]; then exec {input}>&-; return 1; fi
  fast="$(printf '%s\n' "$4" | PGPASSWORD="$2" timeout 25s psql "$(conninfo "$1")" "${PSQL_OPTIONS[@]}" 2>&1)" || { exec {input}>&-; return 1; }
  printf '%s\n' "$5" >&"${input}"
  exec {input}>&-
  while read -r -t 25 line <&"${output}"; do
    case "${line}" in *"ERROR:  40001") transcript=40001 ;; esac
  done
  exec {output}<&-
  if wait "${pid}"; then transcript=committed; fi
  case "${fast}" in *fast-committed) printf 'slow=slow-commit %s fast=fast-committed' "${transcript}" ;; *) return 1 ;; esac
}

cmd_live04_probes() {
  # Agent B's list for DSQL-LIVE-04. Synthetic objects in ${SMOKE_SCHEMA} only;
  # no admin token. Outcomes the driver needs as facts are RECORDED.
  prepare_database_access
  say "plan on ${ENDPOINT}: runtime probes (session settings, timeouts, read only, clock,"
  say "      catalog), migrator DDL probes on ${SMOKE_SCHEMA}.b_probe (dropped at the end),"
  say "      two OCC races on synthetic rows (deleted at the end)."
  need_apply
  local table out token id run_id org
  table="${SMOKE_SCHEMA}.smoke_items"
  run_id="$(cat /proc/sys/kernel/random/uuid)"
  org="$(cat /proc/sys/kernel/random/uuid)"
  PROBE_RUNTIME_TOKEN="$(make_token runtime user)"
  PROBE_MIGRATOR_TOKEN="$(make_token migrator user)"
  PROBE_RUN_ID="${run_id}"
  PROBE_SUFFIX="$(probe_suffix)"
  # shellcheck disable=SC2317  # invoked by trap
  clean_probes() {
    local status=$? failed=0 object
    trap - EXIT INT TERM
    clean_rows "${PROBE_RUNTIME_TOKEN}" "${PROBE_RUN_ID}" || failed=1
    for object in c_colpriv c_slots c_child c_parent b_probe2 b_probe b_digest; do
      drop_fixture "${SMOKE_SCHEMA}.${object}_${PROBE_SUFFIX}" "${PROBE_MIGRATOR_TOKEN}" || failed=1
    done
    if [ "${failed}" != 0 ]; then result CLEAN-04 FAIL "probe cleanup not verified"; exit 1; fi
    result CLEAN-04 PASS "disposable relations and run rows absent"
    exit "${status}"
  }
  trap clean_probes EXIT
  trap 'exit 1' INT TERM
  token="${PROBE_RUNTIME_TOKEN}"

  # B-CONN-01: the backend's connection options.
  out="$(PGPASSWORD="${token}" psql "$(conninfo "${RUNTIME_DB_ROLE}") ssl_min_protocol_version=TLSv1.2 keepalives=1 options='-c timezone=UTC'" \
    -X -q -A -t -v VERBOSITY=sqlstate -c 'SHOW timezone' -c 'SHOW ssl' 2>&1 | tr '\n' '|' | cut -c1-120)"
  if [ "${out}" = "UTC|on|" ]; then result B-CONN-01 PASS "${out}"; else result B-CONN-01 FAIL "unexpected session settings"; fi

  # B-TO-01: transaction-local timeouts (data for agent C's decision tree).
  result "TO-01a" "RECORDED" "$(printf '%s\n' "BEGIN;" "SELECT set_config('statement_timeout', '100ms', true);" \
    "\\echo sleep" "SELECT pg_sleep(1);" "ROLLBACK;" | session_sql "${RUNTIME_DB_ROLE}" "${token}")"
  result "TO-01b" "RECORDED" "$(printf '%s\n' "BEGIN;" "SELECT set_config('lock_timeout', '100ms', true);" \
    "SHOW lock_timeout;" "ROLLBACK;" | session_sql "${RUNTIME_DB_ROLE}" "${token}")"

  # B-F8-01: read-only repeatable read transactions.
  out="$(printf '%s\n' "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;" "SELECT count(*) >= 0 FROM ${table};" \
    "\\echo insert" "INSERT INTO ${table} (run_id, organization_id, label) VALUES ('${run_id}', '${org}', 'f8');" \
    "ROLLBACK;" | session_sql "${RUNTIME_DB_ROLE}" "${token}")"
  case "${out}" in
    "t|insert|ERROR:  25006|") result "B-F8-01a" "PASS" "${out}" ;;
    *) result "B-F8-01a" "FAIL" "${out}" ;;
  esac
  result "B-F8-01b" "RECORDED" "$(printf '%s\n' "BEGIN;" "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;" \
    "SELECT 'set-ok';" "ROLLBACK;" | session_sql "${RUNTIME_DB_ROLE}" "${token}")"

  # B-CLK-01: clock type.
  out="$(run_sql "${RUNTIME_DB_ROLE}" "${token}" "SELECT pg_typeof(CURRENT_TIMESTAMP AT TIME ZONE 'UTC')")"
  if [ "${out}" = "timestamp without time zone" ]; then result "B-CLK-01" "PASS" "${out}"; else result "B-CLK-01" "FAIL" "${out}"; fi

  # B-CAT-01: catalog reads of the baseline reconcilers, as the runtime role.
  result "B-CAT-01a" "RECORDED" "$(try_sql_value "${token}" "SELECT string_agg(a.attname || ':' || format_type(a.atttypid, a.atttypmod), ',' ORDER BY a.attnum) FROM pg_attribute a WHERE a.attrelid = '${table}'::regclass AND a.attnum > 0 AND NOT a.attisdropped")"
  result "B-CAT-01b" "RECORDED" "$(try_sql_value "${token}" "SELECT i.indisunique || '/' || i.indisvalid || '/' || i.indisready FROM pg_index i WHERE i.indrelid = '${table}'::regclass AND i.indisprimary")"
  result "B-CAT-01c" "RECORDED" "$(try_sql_value "${token}" "SELECT c.relacl::text[] FROM pg_class c WHERE c.oid = '${table}'::regclass")"
  result "B-CAT-01d" "RECORDED" "$(try_sql_value "${token}" "SELECT n.nspacl::text[] FROM pg_namespace n WHERE n.nspname = '${SMOKE_SCHEMA}'")"
  result "B-CAT-01e" "RECORDED" "$(try_sql_value "${token}" "SELECT count(*) || ':' || coalesce(string_agg(d.defaclacl::text, ' '), '') FROM pg_default_acl d")"
  result "B-CAT-01f" "RECORDED" "$(try_sql_value "${token}" "SELECT count(*) FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.member WHERE r.rolname = '${RUNTIME_DB_ROLE}'")"
  result "B-CAT-01g" "RECORDED" "$(try_sql_value "${token}" "SELECT has_function_privilege('${RUNTIME_DB_ROLE}', 'pg_catalog.now()', 'EXECUTE')")"
  result "B-CAT-01h" "RECORDED" "$(try_sql_value "${token}" "SELECT a.attacl::text[] FROM pg_attribute a WHERE a.attrelid = '${table}'::regclass AND a.attnum > 0")"
  result "B-CAT-01i" "RECORDED" "$(try_sql_value "${token}" "SELECT pg_has_role(current_user, r.oid, 'MEMBER') FROM pg_roles r WHERE r.rolname = current_user")"
  result "B-CAT-01j" "RECORDED" "$(try_sql_value "${token}" "SELECT (to_regprocedure('pg_catalog.now()') IS NOT NULL) || '/' || (pg_get_functiondef('pg_catalog.now()'::regprocedure) IS NOT NULL)")"

  # B-DDL-01: driver primitives, as the migrator.
  local mtoken job
  mtoken="${PROBE_MIGRATOR_TOKEN}"
  result "B-DDL-01a" "RECORDED" "$(try_sql "${MIGRATOR_DB_ROLE}" "${mtoken}" "CREATE TABLE IF NOT EXISTS ${SMOKE_SCHEMA}.b_probe_${PROBE_SUFFIX} (id int PRIMARY KEY, v text)")"
  result "B-DDL-01b" "RECORDED" "repeat: $(try_sql "${MIGRATOR_DB_ROLE}" "${mtoken}" "CREATE TABLE IF NOT EXISTS ${SMOKE_SCHEMA}.b_probe_${PROBE_SUFFIX} (id int PRIMARY KEY, v text)")"
  result "B-DDL-01c" "RECORDED" "$(printf '%s\n' "BEGIN;" "CREATE TABLE ${SMOKE_SCHEMA}.b_probe2_${PROBE_SUFFIX} (id int);" \
    "\\echo insert" "INSERT INTO ${SMOKE_SCHEMA}.b_probe_${PROBE_SUFFIX} VALUES (1, 'x');" "ROLLBACK;" | session_sql "${MIGRATOR_DB_ROLE}" "${mtoken}")"
  job="$(run_sql "${MIGRATOR_DB_ROLE}" "${mtoken}" "CREATE UNIQUE INDEX ASYNC b_probe_v_${PROBE_SUFFIX} ON ${SMOKE_SCHEMA}.b_probe_${PROBE_SUFFIX} (v)" 2>&1 | tail -1 | cut -c1-90)"
  case "${job}" in ""|*[!0-9a-zA-Z_-]*) fail "invalid job identifier" ;; esac
  result "B-DDL-01d" "RECORDED" "job_id=${job}"
  local ddl_wait ddl_valid
  ddl_wait="$(try_sql_value_as "${MIGRATOR_DB_ROLE}" "${mtoken}" "SELECT sys.wait_for_job('${job}')")"
  ddl_valid="$(try_sql_value_as "${MIGRATOR_DB_ROLE}" "${mtoken}" "SELECT i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid WHERE c.relname = 'b_probe_v_${PROBE_SUFFIX}'")"
  # Agent B: the return type is proven, not assumed (the job is already done).
  out="wait_for_job=${ddl_wait} type=$(try_sql_value_as "${MIGRATOR_DB_ROLE}" "${mtoken}" "SELECT pg_typeof(sys.wait_for_job('${job}'))::text") valid=${ddl_valid}"
  if [ "$(bool_list "${ddl_wait}")/$(bool_list "${ddl_valid}")" = "t/t" ]; then
    result "B-DDL-01e" "PASS" "${out}"
  else
    result "B-DDL-01e" "FAIL" "${out}"
  fi
  run_sql "${MIGRATOR_DB_ROLE}" "${mtoken}" "DROP INDEX ${SMOKE_SCHEMA}.b_probe_v_${PROBE_SUFFIX}" >/dev/null
  drop_fixture "${SMOKE_SCHEMA}.b_probe_${PROBE_SUFFIX}" "${mtoken}" || fail "fixture cleanup failed"
  result B-DDL-01f PASS "probe removed"

  # B-DG-01: digest columns with CHECK constraints that use encode/decode.
  local dg_table dg_create dg_job dg_out dg_ok dg_dup dg_upper dg_bad dg_mix
  dg_table="${SMOKE_SCHEMA}.b_digest_${PROBE_SUFFIX}"
  dg_create="$(try_sql "${MIGRATOR_DB_ROLE}" "${mtoken}" "CREATE TABLE IF NOT EXISTS ${dg_table} (id int PRIMARY KEY, d bytea NOT NULL, d_hex text NOT NULL, CHECK (char_length(d_hex) = 64 AND encode(decode(d_hex, 'hex'), 'hex') = d_hex), CHECK (d_hex = encode(d, 'hex')))")"
  [ "${dg_create}" = OK ] || fail "digest constraint creation failed"
  if [ "${dg_create}" = "OK" ]; then
    dg_job="$(run_sql "${MIGRATOR_DB_ROLE}" "${mtoken}" "CREATE UNIQUE INDEX ASYNC b_digest_hex_${PROBE_SUFFIX} ON ${dg_table} (d_hex)" 2>&1 | tail -1 | cut -c1-90)"
    case "${dg_job}" in ""|*[!0-9a-zA-Z_-]*) fail "invalid job identifier" ;; esac
    dg_out="$(try_sql_value_as "${MIGRATOR_DB_ROLE}" "${mtoken}" "SELECT sys.wait_for_job('${dg_job}')")"
    [ "$(bool_list "${dg_out}")" = t ] || fail "digest index job failed"
    dg_out="$(try_sql_value_as "${MIGRATOR_DB_ROLE}" "${mtoken}" "SELECT i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid WHERE c.relname = 'b_digest_hex_${PROBE_SUFFIX}'")"
    [ "$(bool_list "${dg_out}")" = t ] || fail "digest index invalid"
    result "B-DG-01b" "PASS" "digest index ready"
    dg_ok="$(try_sql "${MIGRATOR_DB_ROLE}" "${mtoken}" "INSERT INTO ${dg_table} SELECT 1, d, encode(d, 'hex') FROM (SELECT decode(md5('a') || md5('b'), 'hex') AS d) s")"
    dg_dup="$(try_sql "${MIGRATOR_DB_ROLE}" "${mtoken}" "INSERT INTO ${dg_table} SELECT 2, d, encode(d, 'hex') FROM (SELECT decode(md5('a') || md5('b'), 'hex') AS d) s")"
    dg_upper="$(try_sql "${MIGRATOR_DB_ROLE}" "${mtoken}" "INSERT INTO ${dg_table} SELECT 3, d, upper(encode(d, 'hex')) FROM (SELECT decode(md5('c') || md5('d'), 'hex') AS d) s")"
    dg_bad="$(try_sql "${MIGRATOR_DB_ROLE}" "${mtoken}" "INSERT INTO ${dg_table} VALUES (4, '\x00'::bytea, repeat('zz', 32))")"
    dg_mix="$(try_sql "${MIGRATOR_DB_ROLE}" "${mtoken}" "INSERT INTO ${dg_table} SELECT 5, decode(md5('e') || md5('f'), 'hex'), encode(decode(md5('g') || md5('h'), 'hex'), 'hex')")"
    result "B-DG-01" "$(dg01_verdict "${dg_ok}" "${dg_dup}" "${dg_upper}" "${dg_bad}" "${dg_mix}")" \
      "valid=${dg_ok}; duplicate=${dg_dup}; upper=${dg_upper}; bad hex=${dg_bad}; mismatch=${dg_mix}"
    run_sql "${MIGRATOR_DB_ROLE}" "${mtoken}" "DROP INDEX ${SMOKE_SCHEMA}.b_digest_hex_${PROBE_SUFFIX}" >/dev/null
  drop_fixture "${SMOKE_SCHEMA}.b_digest_${PROBE_SUFFIX}" "${mtoken}" || fail "fixture cleanup failed"
  result B-DG-01c PASS "probe removed"
  fi

  # B-OCC-03: two inserts of one primary key; where and how does the loser fail?
  id="$(cat /proc/sys/kernel/random/uuid)"
  out="$(race "${RUNTIME_DB_ROLE}" "${token}" \
    "BEGIN; INSERT INTO ${table} (id, run_id, organization_id, label) VALUES ('${id}', '${run_id}', '${org}', 'occ3-slow'); \\echo slow-inserted" \
    "BEGIN; INSERT INTO ${table} (id, run_id, organization_id, label) VALUES ('${id}', '${run_id}', '${org}', 'occ3-fast'); COMMIT; \\echo fast-committed" \
    "\\echo slow-commit
COMMIT;")"
  [ -n "${out}" ] || fail "missing primary-key race outcome"
  result "B-OCC-03" "RECORDED" "${out}"

  # B-OCC-04: SELECT FOR UPDATE in two sessions; the later commit must get 40001.
  id="$(run_sql "${RUNTIME_DB_ROLE}" "${token}" "INSERT INTO ${table} (run_id, organization_id, label) VALUES ('${run_id}', '${org}', 'occ4') RETURNING id")"
  out="$(race "${RUNTIME_DB_ROLE}" "${token}" \
    "BEGIN; SELECT version FROM ${table} WHERE id = '${id}' FOR UPDATE; UPDATE ${table} SET version = version + 1 WHERE id = '${id}';" \
    "BEGIN; SELECT version FROM ${table} WHERE id = '${id}' FOR UPDATE; UPDATE ${table} SET version = version + 1 WHERE id = '${id}'; COMMIT; \\echo fast-committed" \
    "\\echo slow-commit
COMMIT;")"
  case "${out}" in
    *slow-commit*40001*fast=*fast-committed*) result "B-OCC-04" "PASS" "${out}" ;;
    *) result "B-OCC-04" "FAIL" "${out}" ;;
  esac

  # ---- agent C's list (contract chapter 7.4)
  # CT-01: catalog sources of the L6 validator, as the runtime role.
  result "CT-01a" "RECORDED" "$(try_sql_value "${token}" "SELECT c.relname || ':' || c.relkind || ':' || c.relowner::regrole FROM pg_class c WHERE c.oid = '${table}'::regclass")"
  result "CT-01b" "RECORDED" "S/I/U/D/T/R: $(try_sql_value "${token}" "SELECT has_table_privilege('${table}', 'SELECT') || '/' || has_table_privilege('${table}', 'INSERT') || '/' || has_table_privilege('${table}', 'UPDATE') || '/' || has_table_privilege('${table}', 'DELETE') || '/' || has_table_privilege('${table}', 'TRUNCATE') || '/' || has_table_privilege('${table}', 'REFERENCES')")"
  result "CT-01c" "RECORDED" "super/createrole/createdb/bypassrls/inherit: $(try_sql_value "${token}" "SELECT rolsuper || '/' || rolcreaterole || '/' || rolcreatedb || '/' || rolbypassrls || '/' || rolinherit FROM pg_roles WHERE rolname = current_user")"
  result "CT-01d" "RECORDED" "pg_auth_members: $(try_sql_value "${token}" "SELECT count(*) FROM pg_auth_members")"
  result "CT-01e" "RECORDED" "pg_proc: $(try_sql_value "${token}" "SELECT count(*) FROM pg_proc")"
  result "CT-01f" "RECORDED" "information_schema.routines: $(try_sql_value "${token}" "SELECT count(*) FROM information_schema.routines")"
  result "CT-01g" "RECORDED" "pg_get_functiondef: $(try_sql_value "${token}" "SELECT length(pg_get_functiondef('pg_catalog.now()'::regprocedure)) > 0")"
  result "CT-02b" "RECORDED" "runtime reads sys.iam_pg_role_mappings: $(try_sql_value "${token}" "SELECT count(*) FROM sys.iam_pg_role_mappings")"

  # TT-01: audit settings cannot be changed by the runtime role.
  result "TT-01a" "RECORDED" "$(try_sql_value "${token}" "SELECT coalesce(current_setting('dsql_audit.log_parameter', true), '-') || '|' || coalesce(current_setting('dsql_audit.log_parameter_max_size', true), '-') || '|' || coalesce(current_setting('log_parameter_max_length', true), '-') || '|' || coalesce(current_setting('transaction_isolation', true), '-') || '|' || coalesce(current_setting('default_transaction_isolation', true), '-') || '|' || coalesce(current_setting('statement_timeout', true), '-') || '|' || coalesce(current_setting('lock_timeout', true), '-')")"
  result "TT-01b" "RECORDED" "pg_db_role_setting rows: $(try_sql_value "${token}" "SELECT count(*) FROM pg_db_role_setting")"
  local tt_set tt_member
  tt_set="$(try_sql "${RUNTIME_DB_ROLE}" "${token}" "SET dsql_audit.log_parameter = on")"
  tt_member="$(try_sql_value "${token}" "SELECT pg_has_role(current_user, 'pg_dsql_audit_admin', 'MEMBER')")"
  # A SET refused with 42704 is the fact "no such parameter", recorded as such.
  result "TT-01" "$(tt01_verdict "${tt_set}" "${tt_member}")" "SET: ${tt_set}; audit admin member: ${tt_member}"

  # SQL-F: SKIP LOCKED (the read-only path is B-F8-01, the options B-CONN-01).
  result "SQL-F" "RECORDED" "FOR UPDATE SKIP LOCKED: $(try_sql_value "${token}" "SELECT count(*) FROM (SELECT id FROM ${table} WHERE run_id = '${run_id}' FOR UPDATE SKIP LOCKED) s")"

  # PRIV-X: no truncate, no role switch.

  expect_refused "PRIV-X2" "${token}" "SELECT set_config('role', '${MIGRATOR_DB_ROLE}', false)"
  expect_refused "PRIV-X3" "${token}" "SET SESSION AUTHORIZATION ${MIGRATOR_DB_ROLE}"

  # CP-01: column privileges (F34, C-16).
  local cp_grant cp_a cp_b cp_has
  run_sql "${MIGRATOR_DB_ROLE}" "${mtoken}" "CREATE TABLE IF NOT EXISTS ${SMOKE_SCHEMA}.c_colpriv_${PROBE_SUFFIX} (id int PRIMARY KEY, a text, b text)" >/dev/null
  run_sql "${MIGRATOR_DB_ROLE}" "${mtoken}" "INSERT INTO ${SMOKE_SCHEMA}.c_colpriv_${PROBE_SUFFIX} VALUES (1, 'a', 'b')" >/dev/null
  expect_refused "PRIV-X1" "${token}" "TRUNCATE ${SMOKE_SCHEMA}.c_colpriv_${PROBE_SUFFIX}"
  cp_grant="$(try_sql "${MIGRATOR_DB_ROLE}" "${mtoken}" "GRANT SELECT, UPDATE (a) ON ${SMOKE_SCHEMA}.c_colpriv_${PROBE_SUFFIX} TO ${RUNTIME_DB_ROLE}")"
  cp_a="$(try_sql "${RUNTIME_DB_ROLE}" "${token}" "UPDATE ${SMOKE_SCHEMA}.c_colpriv_${PROBE_SUFFIX} SET a = 'a2' WHERE id = 1")"
  cp_b="$(try_sql "${RUNTIME_DB_ROLE}" "${token}" "UPDATE ${SMOKE_SCHEMA}.c_colpriv_${PROBE_SUFFIX} SET b = 'b2' WHERE id = 1")"
  cp_has="$(try_sql_value "${token}" "SELECT has_column_privilege('${SMOKE_SCHEMA}.c_colpriv_${PROBE_SUFFIX}', 'b', 'UPDATE')")"
  run_sql "${MIGRATOR_DB_ROLE}" "${mtoken}" "DROP TABLE ${SMOKE_SCHEMA}.c_colpriv_${PROBE_SUFFIX}" >/dev/null
  case "${cp_grant}|${cp_a}|${cp_b}|$(bool_list "${cp_has}")" in
    "OK|OK|ERROR:  42501|f") result "CP-01" "PASS" "column limit holds: a allowed, b 42501" ;;
    *) result "CP-01" "FAIL" "grant=${cp_grant}; a=${cp_a}; b=${cp_b}; has b=${cp_has}" ;;
  esac

  # T-CON-04: two sessions take the same free slot; exactly one may commit.
  local lease_a lease_b out_slots leases
  run_sql "${MIGRATOR_DB_ROLE}" "${mtoken}" "CREATE TABLE IF NOT EXISTS ${SMOKE_SCHEMA}.c_slots_${PROBE_SUFFIX} (pool text, slot_number int, lease_id uuid, expires_at timestamptz, PRIMARY KEY (pool, slot_number))" >/dev/null
  run_sql "${MIGRATOR_DB_ROLE}" "${mtoken}" "INSERT INTO ${SMOKE_SCHEMA}.c_slots_${PROBE_SUFFIX} VALUES ('p', 1, NULL, NULL), ('p', 2, NULL, NULL)" >/dev/null
  run_sql "${MIGRATOR_DB_ROLE}" "${mtoken}" "GRANT SELECT, UPDATE ON ${SMOKE_SCHEMA}.c_slots_${PROBE_SUFFIX} TO ${RUNTIME_DB_ROLE}" >/dev/null
  lease_a="$(cat /proc/sys/kernel/random/uuid)"
  lease_b="$(cat /proc/sys/kernel/random/uuid)"
  out_slots="$(race "${RUNTIME_DB_ROLE}" "${token}" \
    "BEGIN; SELECT slot_number FROM ${SMOKE_SCHEMA}.c_slots_${PROBE_SUFFIX} WHERE pool = 'p' AND (lease_id IS NULL OR expires_at < now()) ORDER BY slot_number LIMIT 1; UPDATE ${SMOKE_SCHEMA}.c_slots_${PROBE_SUFFIX} SET lease_id = '${lease_a}', expires_at = now() + interval '1 minute' WHERE pool = 'p' AND slot_number = 1 AND (lease_id IS NULL OR expires_at < now());" \
    "BEGIN; SELECT slot_number FROM ${SMOKE_SCHEMA}.c_slots_${PROBE_SUFFIX} WHERE pool = 'p' AND (lease_id IS NULL OR expires_at < now()) ORDER BY slot_number LIMIT 1; UPDATE ${SMOKE_SCHEMA}.c_slots_${PROBE_SUFFIX} SET lease_id = '${lease_b}', expires_at = now() + interval '1 minute' WHERE pool = 'p' AND slot_number = 1 AND (lease_id IS NULL OR expires_at < now()); COMMIT; \\echo fast-committed" \
    "\\echo slow-commit
COMMIT;")"
  leases="$(run_sql "${MIGRATOR_DB_ROLE}" "${mtoken}" "SELECT count(*) FROM ${SMOKE_SCHEMA}.c_slots_${PROBE_SUFFIX} WHERE lease_id IS NOT NULL")"
  run_sql "${MIGRATOR_DB_ROLE}" "${mtoken}" "DROP TABLE ${SMOKE_SCHEMA}.c_slots_${PROBE_SUFFIX}" >/dev/null
  case "${out_slots}" in
    *slow-commit*40001*fast=*fast-committed*)
      if [ "${leases}" = "1" ]; then result "T-CON-04" "PASS" "one lease; ${out_slots}"; else result "T-CON-04" "FAIL" "leases=${leases}"; fi
      ;;
    *) result "T-CON-04" "FAIL" "leases=${leases}; ${out_slots}" ;;
  esac

  # T-LIM-01 (last): does an ON DELETE CASCADE count against the row limit? (F36)
  local fk
  run_sql "${MIGRATOR_DB_ROLE}" "${mtoken}" "CREATE TABLE IF NOT EXISTS ${SMOKE_SCHEMA}.c_parent_${PROBE_SUFFIX} (id int PRIMARY KEY)" >/dev/null
  fk="$(try_sql "${MIGRATOR_DB_ROLE}" "${mtoken}" "CREATE TABLE IF NOT EXISTS ${SMOKE_SCHEMA}.c_child_${PROBE_SUFFIX} (id int PRIMARY KEY, parent_id int REFERENCES ${SMOKE_SCHEMA}.c_parent_${PROBE_SUFFIX} (id) ON DELETE CASCADE)")"
  if [ "${fk}" = "OK" ]; then
    run_sql "${MIGRATOR_DB_ROLE}" "${mtoken}" "INSERT INTO ${SMOKE_SCHEMA}.c_parent_${PROBE_SUFFIX} VALUES (1)" >/dev/null
    result "T-LIM-01a" "RECORDED" "2999 children: $(try_sql "${MIGRATOR_DB_ROLE}" "${mtoken}" "INSERT INTO ${SMOKE_SCHEMA}.c_child_${PROBE_SUFFIX} SELECT g, 1 FROM generate_series(1, 2999) g")"
    result "T-LIM-01" "RECORDED" "DELETE parent: $(try_sql "${MIGRATOR_DB_ROLE}" "${mtoken}" "DELETE FROM ${SMOKE_SCHEMA}.c_parent_${PROBE_SUFFIX} WHERE id = 1") (54000 = cascade counted)"
  else
    result "T-LIM-01" "RECORDED" "foreign key refused: ${fk}; cascade not applicable"
  fi
  run_sql "${MIGRATOR_DB_ROLE}" "${mtoken}" "DROP TABLE IF EXISTS ${SMOKE_SCHEMA}.c_child_${PROBE_SUFFIX}" >/dev/null
  run_sql "${MIGRATOR_DB_ROLE}" "${mtoken}" "DROP TABLE IF EXISTS ${SMOKE_SCHEMA}.c_parent_${PROBE_SUFFIX}" >/dev/null
}

try_sql_value() {
  # Runtime role: the value of one query, or its refusal.
  try_sql_value_as "${RUNTIME_DB_ROLE}" "$1" "$2"
}

try_sql_value_as() {
  local output
  if output="$(PGPASSWORD="$2" psql "$(conninfo "$1")" "${PSQL_OPTIONS[@]}" -c "$3" 2>&1)"; then
    printf '%s\n' "${output}" | tr '\n' ' ' | cut -c1-200
  else
    printf 'refused: %s\n' "$(safe_sql_error "${output}")"
  fi
}

# ---------------------------------------------------------------- phase 0 roles

write_ci_trust() {
  # $1 directory: the owner statement of trust.json plus one GitHub OIDC statement.
  cat > "$1/ci-trust.json" <<EOF
{
  "Version": "2012-10-17",
  "Statement": [
    {"Sid": "OwnerRoleOfThisAccountOnly", "Effect": "Allow", "Principal": {"AWS": "${TRUSTED_PRINCIPAL_ARN}"},
     "Action": "sts:AssumeRole", "Condition": {"StringEquals": {"aws:PrincipalAccount": "${ACCOUNT_ID}"}}},
    {"Sid": "GitHubDsqlCiBranchOnly", "Effect": "Allow",
     "Principal": {"Federated": "arn:aws:iam::${ACCOUNT_ID}:oidc-provider/${CI_OIDC_HOST}"},
     "Action": "sts:AssumeRoleWithWebIdentity",
     "Condition": {"StringEquals": {"${CI_OIDC_HOST}:aud": "${CI_AUDIENCE}", "${CI_OIDC_HOST}:sub": "${CI_SUBJECT}"}}}
  ]
}
EOF
}

write_meter_policies() {
  # $1 directory: boundary, inline policy and trust of the meter role.
  cat > "$1/meter-boundary.json" <<EOF
{
  "Version": "2012-10-17",
  "Statement": [
    {"Sid": "ReadMetricStatisticsOnly", "Effect": "Allow", "Action": "cloudwatch:GetMetricStatistics", "Resource": "*"},
    {"Sid": "NothingElseEver", "Effect": "Deny", "NotAction": "cloudwatch:GetMetricStatistics", "Resource": "*"}
  ]
}
EOF
  cat > "$1/meter.json" <<EOF
{
  "Version": "2012-10-17",
  "Statement": [
    {"Sid": "ReadMetricStatisticsOnly", "Effect": "Allow", "Action": "cloudwatch:GetMetricStatistics", "Resource": "*"}
  ]
}
EOF
  cat > "$1/meter-trust.json" <<EOF
{
  "Version": "2012-10-17",
  "Statement": [
    {"Sid": "GitHubDsqlCiBranchOnly", "Effect": "Allow",
     "Principal": {"Federated": "arn:aws:iam::${ACCOUNT_ID}:oidc-provider/${CI_OIDC_HOST}"},
     "Action": "sts:AssumeRoleWithWebIdentity",
     "Condition": {"StringEquals": {"${CI_OIDC_HOST}:aud": "${CI_AUDIENCE}", "${CI_OIDC_HOST}:sub": "${CI_SUBJECT}"}}}
  ]
}
EOF
}

ensure_meter_role() {
  # $1 directory with the files of write_meter_policies. Idempotent; read back.
  local boundary_arn="arn:aws:iam::${ACCOUNT_ID}:policy${IAM_PATH}${METER_BOUNDARY_NAME}" version current wanted error
  if aws_admin iam get-policy --policy-arn "${boundary_arn}" >/dev/null 2>&1; then
    version="$(aws_admin iam get-policy --policy-arn "${boundary_arn}" --query Policy.DefaultVersionId --output text)"
    current="$(aws_admin iam get-policy-version --policy-arn "${boundary_arn}" --version-id "${version}" --query PolicyVersion.Document --output json | normalized_json)"
    wanted="$(normalized_json < "$1/meter-boundary.json")"
    if [ "${current}" != "${wanted}" ]; then fail "the meter boundary differs from this script; review it by hand"; fi
  else
    aws_admin iam create-policy --path "${IAM_PATH}" --policy-name "${METER_BOUNDARY_NAME}" \
      --policy-document "file://$1/meter-boundary.json" --tags "${TAGS[@]}" >/dev/null
    say "meter boundary created"
  fi
  if aws_admin iam get-role --role-name "${METER_ROLE}" >/dev/null 2>&1; then
    aws_admin iam update-assume-role-policy --role-name "${METER_ROLE}" --policy-document "file://$1/meter-trust.json"
    aws_admin iam put-role-permissions-boundary --role-name "${METER_ROLE}" --permissions-boundary "${boundary_arn}"
  else
    error="$(aws_admin iam get-role --role-name "${METER_ROLE}" 2>&1 >/dev/null || true)"
    case "${error}" in *NoSuchEntity*) ;; *) fail "cannot read role ${METER_ROLE}" ;; esac
    aws_admin iam create-role --path "${IAM_PATH}" --role-name "${METER_ROLE}" \
      --assume-role-policy-document "file://$1/meter-trust.json" --permissions-boundary "${boundary_arn}" \
      --max-session-duration "${ROLE_SESSION_SECONDS}" --description "Sujuvast dev CI: TotalDPU read only" \
      --tags "${TAGS[@]}" >/dev/null
    say "role ${METER_ROLE} created"
  fi
  aws_admin iam put-role-policy --role-name "${METER_ROLE}" --policy-name dsql-meter --policy-document "file://$1/meter.json"
  if [ "$(aws_admin iam list-role-policies --role-name "${METER_ROLE}" --query 'PolicyNames' --output text)" != "dsql-meter" ]; then
    fail "${METER_ROLE} inline policies are not exactly dsql-meter"
  fi
  if [ -n "$(aws_admin iam list-attached-role-policies --role-name "${METER_ROLE}" --query 'AttachedPolicies[].PolicyArn' --output text)" ]; then
    fail "${METER_ROLE} has attached managed policies"
  fi
  current="$(aws_admin iam get-role --role-name "${METER_ROLE}" --query Role.AssumeRolePolicyDocument --output json | normalized_json)"
  wanted="$(normalized_json < "$1/meter-trust.json")"
  if [ "${current}" != "${wanted}" ]; then result "CI-METER" "FAIL" "the meter trust read back differs"; exit 1; fi
  result "CI-METER" "PASS" "${METER_ROLE}: cloudwatch:GetMetricStatistics only, ${CI_SUBJECT}"
}

require_runtime_role_shape() {
  # The runtime role must be exactly what bootstrap-iam made before CI may use it.
  local inline attached boundary
  boundary="$(aws_admin iam get-role --role-name "${RUNTIME_ROLE}" --query Role.PermissionsBoundary.PermissionsBoundaryArn --output text)"
  if [ "${boundary}" != "${BOUNDARY_ARN}" ]; then fail "${RUNTIME_ROLE} lacks the boundary ${BOUNDARY_ARN}"; fi
  inline="$(aws_admin iam list-role-policies --role-name "${RUNTIME_ROLE}" --query 'PolicyNames' --output text)"
  if [ "${inline}" != "dsql-connect" ]; then fail "${RUNTIME_ROLE} inline policies are not exactly dsql-connect"; fi
  attached="$(aws_admin iam list-attached-role-policies --role-name "${RUNTIME_ROLE}" --query 'AttachedPolicies[].PolicyArn' --output text)"
  if [ -n "${attached}" ]; then fail "${RUNTIME_ROLE} has attached managed policies"; fi
}

set_runtime_trust() {
  # $1 trust file; the trust is read back and must equal the file.
  local current wanted
  aws_admin iam update-assume-role-policy --role-name "${RUNTIME_ROLE}" --policy-document "file://$1"
  current="$(aws_admin iam get-role --role-name "${RUNTIME_ROLE}" --query Role.AssumeRolePolicyDocument --output json | normalized_json)"
  wanted="$(normalized_json < "$1")"
  if [ "${current}" != "${wanted}" ]; then result "CI-TRUST" "FAIL" "the trust read back differs"; exit 1; fi
}

cmd_bootstrap_ci() {
  resolve_account_and_cluster
  require_trail
  local provider_arn="arn:aws:iam::${ACCOUNT_ID}:oidc-provider/${CI_OIDC_HOST}" clients
  say "plan: IAM OIDC provider ${CI_OIDC_HOST} (audience ${CI_AUDIENCE}; created only if missing, free)"
  say "      and one trust statement on ${RUNTIME_ROLE}: AssumeRoleWithWebIdentity for exactly"
  say "      sub=${CI_SUBJECT}"
  say "      Role ${METER_ROLE} (boundary ${METER_BOUNDARY_NAME}): cloudwatch:GetMetricStatistics"
  say "      only, same exact subject, for the DPU gate. The runtime boundary stays unchanged."
  say "      No access key, no billed resource."
  need_apply
  WORK_DIR="$(mktemp -d)"
  trap remove_work_dir EXIT
  write_policies "${WORK_DIR}"
  require_boundary
  require_runtime_role_shape
  if aws_admin iam get-open-id-connect-provider --open-id-connect-provider-arn "${provider_arn}" >/dev/null 2>&1; then
    clients="$(aws_admin iam get-open-id-connect-provider --open-id-connect-provider-arn "${provider_arn}" --query 'ClientIDList' --output text)"
    if [ "${clients}" != "${CI_AUDIENCE}" ]; then fail "the existing GitHub OIDC provider has other audiences; review by hand"; fi
    say "OIDC provider exists with the audience ${CI_AUDIENCE} only"
  else
    aws_admin iam create-open-id-connect-provider --url "https://${CI_OIDC_HOST}" \
      --client-id-list "${CI_AUDIENCE}" --tags "${TAGS[@]}" >/dev/null
    say "OIDC provider created"
  fi
  write_ci_trust "${WORK_DIR}"
  set_runtime_trust "${WORK_DIR}/ci-trust.json"
  result "CI-TRUST" "PASS" "${RUNTIME_ROLE}: owner + ${CI_SUBJECT}"
  write_meter_policies "${WORK_DIR}"
  ensure_meter_role "${WORK_DIR}"
  say "Repository variables: DSQL_CI_ROLE_ARN=${RUNTIME_ROLE_ARN}"
  say "  DSQL_CI_METER_ROLE_ARN=arn:aws:iam::${ACCOUNT_ID}:role${IAM_PATH}${METER_ROLE}"
  say "  DSQL_ACCOUNT_ID, DSQL_CLUSTER_ID and DSQL_CI_ENABLED=true."
  say "A later bootstrap-iam --apply resets the runtime trust to the owner only (CI off)."
}

cmd_bootstrap_ci_remove() {
  resolve_account_and_cluster
  say "plan: ${RUNTIME_ROLE} trusts the owner only again (trust.json of bootstrap-iam);"
  say "      ${METER_ROLE} and ${METER_BOUNDARY_NAME} are removed."
  say "      The OIDC provider stays if it was not made by this script (tag managed-by)."
  need_apply
  local provider_arn="arn:aws:iam::${ACCOUNT_ID}:oidc-provider/${CI_OIDC_HOST}" tag
  WORK_DIR="$(mktemp -d)"
  trap remove_work_dir EXIT
  write_policies "${WORK_DIR}"
  set_runtime_trust "${WORK_DIR}/trust.json"
  result "CI-TRUST" "PASS" "${RUNTIME_ROLE}: owner only"
  if aws_admin iam get-role --role-name "${METER_ROLE}" >/dev/null 2>&1; then
    aws_admin iam delete-role-policy --role-name "${METER_ROLE}" --policy-name dsql-meter
    aws_admin iam delete-role --role-name "${METER_ROLE}"
  fi
  if aws_admin iam get-policy --policy-arn "arn:aws:iam::${ACCOUNT_ID}:policy${IAM_PATH}${METER_BOUNDARY_NAME}" >/dev/null 2>&1; then
    aws_admin iam delete-policy --policy-arn "arn:aws:iam::${ACCOUNT_ID}:policy${IAM_PATH}${METER_BOUNDARY_NAME}"
  fi
  result "CI-METER" "PASS" "${METER_ROLE} and its boundary removed"
  tag="$(aws_admin iam list-open-id-connect-provider-tags --open-id-connect-provider-arn "${provider_arn}" \
    --query "Tags[?Key=='managed-by'].Value" --output text 2>/dev/null || true)"
  if [ "${tag}" = "dsql-live-01" ]; then
    aws_admin iam delete-open-id-connect-provider --open-id-connect-provider-arn "${provider_arn}"
    result "CI-OIDC" "PASS" "the OIDC provider made by this script was deleted"
  else
    result "CI-OIDC" "info" "the OIDC provider was not made by this script and stays"
  fi
}

require_boundary() {
  # The boundary of bootstrap-iam must exist and match this script exactly.
  local version current wanted
  if ! aws_admin iam get-policy --policy-arn "${BOUNDARY_ARN}" >/dev/null 2>&1; then
    fail "the boundary ${BOUNDARY_ARN} does not exist: run bootstrap-iam --apply first"
  fi
  version="$(aws_admin iam get-policy --policy-arn "${BOUNDARY_ARN}" --query Policy.DefaultVersionId --output text)"
  current="$(aws_admin iam get-policy-version --policy-arn "${BOUNDARY_ARN}" --version-id "${version}" --query PolicyVersion.Document --output json | normalized_json)"
  wanted="$(normalized_json < "${WORK_DIR}/boundary.json")"
  if [ "${current}" != "${wanted}" ]; then fail "the boundary policy differs from this script; review it by hand"; fi
}

cmd_phase0_iam() {
  resolve_account_and_cluster
  require_trail
  say "plan: roles ${PHASE0_ROLES[*]} under ${PHASE0_IAM_PATH} with the boundary ${BOUNDARY_ARN}"
  say "      (dsql:DbConnect on ${CLUSTER_ARN} only, DbConnectAdmin denied), the same trust"
  say "      (owner role + account) and inline dsql-connect. No access key, nothing billed."
  say "      Removed in P7 with phase0-iam-remove."
  need_apply
  local role arn
  WORK_DIR="$(mktemp -d)"
  trap remove_work_dir EXIT
  write_policies "${WORK_DIR}"
  require_boundary
  for role in "${PHASE0_ROLES[@]}"; do
    ensure_role "${role}" "${WORK_DIR}" "Sujuvast dev phase 0 probe role (C-15), removed in P7" "${PHASE0_IAM_PATH}"
  done
  say "waiting 10 s for IAM propagation"
  sleep 10
  for role in "${PHASE0_ROLES[@]}"; do
    arn="arn:aws:iam::${ACCOUNT_ID}:role${PHASE0_IAM_PATH}${role}"
    if aws_admin sts assume-role --role-arn "${arn}" --role-session-name dsql-phase0-check \
        --duration-seconds 900 --query AssumedRoleUser.Arn --output text >/dev/null 2>&1; then
      result "P0-ASSUME" "PASS" "${arn}"
    else
      result "P0-ASSUME" "FAIL" "${arn} cannot be assumed by the owner session"
      exit 1
    fi
  done
}

cmd_phase0_iam_remove() {
  prepare_database_access
  say "plan: prove from the catalog that no phase 0 mapping, probe role or probe schema is"
  say "      left (run the phase 0 teardown P7 first), then delete ${PHASE0_ROLES[*]} under"
  say "      ${PHASE0_IAM_PATH}. The cluster and the sujuvast-dev roles are not touched."
  need_apply
  local admin_token mappings roles schemas role left
  admin_token="$(make_token owner admin)"
  mappings="$(run_sql admin "${admin_token}" "SELECT count(*) FROM sys.iam_pg_role_mappings WHERE arn LIKE 'arn:aws:iam::${ACCOUNT_ID}:role${PHASE0_IAM_PATH}%'")"
  roles="$(run_sql admin "${admin_token}" "SELECT count(*) FROM pg_roles WHERE rolname LIKE 'probe\_%'")"
  schemas="$(run_sql admin "${admin_token}" "SELECT count(*) FROM pg_namespace WHERE nspname LIKE 'probe%'")"
  admin_token=""
  result "P7-DB" "info" "phase 0 mappings=${mappings} probe roles=${roles} probe schemas=${schemas} (all must be 0)"
  if [ "${mappings}" != "0" ] || [ "${roles}" != "0" ] || [ "${schemas}" != "0" ]; then
    fail "phase 0 objects are left in the database: run the phase 0 teardown (P7) again; IAM roles kept"
  fi
  for role in "${PHASE0_ROLES[@]}"; do
    if aws_admin iam get-role --role-name "${role}" >/dev/null 2>&1; then
      if [ -n "$(aws_admin iam list-attached-role-policies --role-name "${role}" --query 'AttachedPolicies[].PolicyArn' --output text)" ]; then
        fail "role ${role} has attached managed policies; review it by hand"
      fi
      aws_admin iam delete-role-policy --role-name "${role}" --policy-name dsql-connect 2>/dev/null || true
      aws_admin iam delete-role --role-name "${role}"
      say "role ${role} deleted"
    fi
  done
  left="$(aws_admin iam list-roles --path-prefix "${PHASE0_IAM_PATH}" --query 'length(Roles)' --output text)"
  if [ "${left}" = "0" ]; then
    result "P7-IAM" "PASS" "no role is left under ${PHASE0_IAM_PATH}"
  else
    result "P7-IAM" "FAIL" "${left} role(s) left under ${PHASE0_IAM_PATH}"
    exit 1
  fi
}

# ---------------------------------------------------------------- phase 0 in CloudShell

BUNDLE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PHASE0_DIR="${BUNDLE_DIR}/docs/dsql/phase0"
VENV_DIR="${HOME}/.venv-dsql"

cmd_phase0_env() {
  # Agent B's hash-pinned requirements (devtools/requirements-dsql-live.txt).
  local requirements="${BUNDLE_DIR}/devtools/requirements-dsql-live.txt"
  if [ ! -f "${requirements}" ]; then fail "run this from the extracted CloudShell bundle (no ${requirements})"; fi
  if [ "$(uname -m)" != "x86_64" ]; then fail "the hash pins are for x86_64 wheels; this machine is $(uname -m)"; fi
  if ! command -v python3.12 >/dev/null 2>&1; then
    fail "python3.12 is missing: run  sudo dnf install -y python3.12  and repeat (not kept between sessions)"
  fi
  if [ ! -x "${VENV_DIR}/bin/python" ]; then python3.12 -m venv "${VENV_DIR}"; fi
  "${VENV_DIR}/bin/python" -m pip install --quiet --require-hashes --no-deps --only-binary=:all: -r "${requirements}"
  result "PHASE0-ENV" "PASS" "psycopg $("${VENV_DIR}/bin/python" -I -c 'import psycopg; print(psycopg.__version__)') in ${VENV_DIR}"
}

cmd_phase0_run() {
  # The owner types the account id: --confirm-account stays a real check.
  check_cluster_id
  if [ "${CLOUDSHELL}" != "yes" ]; then fail "phase0-run is for AWS CloudShell"; fi
  case "${CONFIRM_ACCOUNT}" in
    ''|*[!0-9]*) fail "--account must be the 12 digit account id, typed by the owner" ;;
  esac
  if [ "${#CONFIRM_ACCOUNT}" != "12" ]; then fail "--account must be the 12 digit account id"; fi
  if [ ! -x "${VENV_DIR}/bin/python" ]; then fail "run phase0-env first"; fi
  if [ ! -f "${PHASE0_DIR}/run_probes.py" ]; then fail "run this from the extracted CloudShell bundle"; fi
  # Agent C L1: only these run_probes options may follow "--"; the endpoint,
  # account, certificate and role ARNs always come from this script.
  local index=0 count="${#PASS_ARGS[@]}"
  while [ "${index}" -lt "${count}" ]; do
    case "${PASS_ARGS[${index}]}" in
      --phase|--suite|--probe-ids|--results-dir|--rv02-max-seconds|--tx-bound-seconds) index=$((index + 2)) ;;
      *) fail "phase0-run allows only --phase, --suite, --probe-ids, --results-dir, --rv02-max-seconds and --tx-bound-seconds after --" ;;
    esac
  done
  if [ "${index}" -ne "${count}" ]; then fail "the last option after -- has no value"; fi
  refuse_libpq_variables
  # Agent C M1: a trail, or the explicit --event-history-only flag (E1, E4).
  require_trail
  ensure_root_cert
  local prefix="arn:aws:iam::${CONFIRM_ACCOUNT}:role${PHASE0_IAM_PATH}"
  ( cd "${BUNDLE_DIR}" && "${VENV_DIR}/bin/python" -I docs/dsql/phase0/run_probes.py --cloudshell \
      --region "${REGION}" --endpoint "${ENDPOINT}" --confirm-cluster-id "${CLUSTER_ID}" \
      --root-cert "${ROOT_CERT}" --confirm-account "${CONFIRM_ACCOUNT}" --i-have-approval \
      --runtime-a-role-arn "${prefix}runtime-a" --runtime-b-role-arn "${prefix}runtime-b" \
      --owner-role-arn "${prefix}owner-probe" "${PASS_ARGS[@]}" )
}

cmd_dpu_window() {
  # TotalDPU of the cluster between --since and --until (UTC), one-minute data.
  check_cluster_id
  local value
  for value in "${SINCE}" "${UNTIL}"; do
    case "${value}" in
      ''|*[!0-9TZ:.-]*) fail "--since and --until must be UTC times such as 2026-12-13T10:00:00Z" ;;
    esac
    date -u -d "${value}" >/dev/null 2>&1 || fail "${value} is not a valid time"
  done
  # At most 1440 data points per call: one-minute data up to a day, hourly beyond.
  local period="60"
  if [ $(( $(date -u -d "${UNTIL}" +%s) - $(date -u -d "${SINCE}" +%s) )) -gt 86400 ]; then period="3600"; fi
  result "DPU-WINDOW" "info" "$(aws_admin cloudwatch get-metric-statistics --namespace AWS/AuroraDSQL --metric-name TotalDPU \
    --dimensions "Name=ClusterId,Value=${CLUSTER_ID}" --start-time "${SINCE}" --end-time "${UNTIL}" \
    --period "${period}" --statistics Sum --query 'sum(Datapoints[].Sum)' --output text) DPU ${SINCE} .. ${UNTIL}"
}

# ---------------------------------------------------------------- dev suite

cmd_dev_suite() {
  check_cluster_id
  say "plan: connect-check, state-check, access-checks, smoke-sql and live04-probes; no bootstrap"
  say "      on ${ENDPOINT}, each as its own process; results (no secret) to \$HOME."
  say "      Every step is idempotent; bootstrap needs a CloudTrail trail (R1)."
  need_apply
  local log step started extra=() failures recorded passes
  log="$(mktemp "${HOME}/sujuvast-dsql-results-XXXXXXXX.txt")"
  started="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  if [ "${CLOUDSHELL}" = "yes" ]; then extra+=(--cloudshell); fi
  # E4: passed on only when the owner gave it; never a default.
  if [ "${AUDIT_MODE}" = "event-history" ]; then extra+=(--event-history-only); fi
  # --from access-checks: resume after a verified state; connect-check and the
  # read-only state-check always run first, so no gate is skipped.
  local steps=(connect-check state-check access-checks smoke-sql live04-probes)
  case "${FROM_STEP}" in
    '') ;;
    access-checks) steps=(connect-check state-check access-checks smoke-sql live04-probes) ;;
    *) fail "--from accepts only access-checks" ;;
  esac
  for step in "${steps[@]}"; do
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
  say "In 15 minutes: bash dsql_dev.sh after-run --cluster-id ${CLUSTER_ID} --since ${started} | tee -a ${log}"
  [ "${failures}" = 0 ] || exit 1
  for step in TRAIL TCP-5432 TLS-01 TLS-HOST SQL-01 STATE-MAP STATE-OWNER STATE-PRIV STATE-SCHEMA CTRL IAM-01 IAM-02 IAM-03 IAM-04 REVOKE-01 RESTORE CONN-01 CRUD-01 CRUD-02 CRUD-03 ORG-01 ORG-02 OCC-01 OCC-02 CONS-01 PRIV-CREATE PRIV-04 PRIV-05 PRIV-06 PRIV-07 PRIV-08 PRIV-09 TOKEN-01 CLEAN-01 B-CONN-01 B-F8-01a B-CLK-01 B-DDL-01e B-DDL-01f B-DG-01b B-DG-01 B-DG-01c TT-01 B-OCC-04 PRIV-X1 CP-01 T-CON-04 CLEAN-04; do
    [ "$(awk -v key="${step}" '$1==key && $2=="PASS"{n++} END{print n+0}' "${log}")" = 1 ] || fail "missing or duplicate check: ${step}"
  done
  say "Diagnostic suite only. No application GO. Review all recorded observations."
}

# ---------------------------------------------------------------- after-run

cmd_after_run() {
  # DPU of the run and the CloudTrail event history of its window (agent C E2,
  # E3). Free APIs; prints counts only. Event history lags up to 15 minutes.
  check_cluster_id
  case "${SINCE}" in
    ''|*[!0-9TZ:-]*) fail "--since must be a UTC time such as 2026-12-13T10:00:00Z" ;;
  esac
  date -u -d "${SINCE}" >/dev/null 2>&1 || fail "--since is not a valid time"
  local now hour admin_events connect_events iam_events kms_events
  now="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  hour="$(date -u -d "${SINCE}" +%Y-%m-%dT%H:00:00Z)"
  result "DPU-RUN" "info" "$(aws_admin cloudwatch get-metric-statistics --namespace AWS/AuroraDSQL --metric-name TotalDPU \
    --dimensions "Name=ClusterId,Value=${CLUSTER_ID}" --start-time "${hour}" --end-time "${now}" \
    --period 3600 --statistics Sum --query 'sum(Datapoints[].Sum)' --output text) DPU since ${hour} (free: 100000 DPU/month)"
  admin_events="$(aws_admin cloudtrail lookup-events --start-time "${SINCE}" --end-time "${now}" \
    --lookup-attributes AttributeKey=EventName,AttributeValue=DbConnectAdmin --query 'length(Events)' --output text)"
  connect_events="$(aws_admin cloudtrail lookup-events --start-time "${SINCE}" --end-time "${now}" \
    --lookup-attributes AttributeKey=EventName,AttributeValue=DbConnect --query 'length(Events)' --output text)"
  kms_events="$(aws_admin cloudtrail lookup-events --start-time "${SINCE}" --end-time "${now}" \
    --lookup-attributes AttributeKey=EventSource,AttributeValue=kms.amazonaws.com --query 'length(Events)' --output text)"
  iam_events="$(aws_admin_in us-east-1 cloudtrail lookup-events --start-time "${SINCE}" --end-time "${now}" \
    --lookup-attributes AttributeKey=EventSource,AttributeValue=iam.amazonaws.com --query 'length(Events)' --output text)"
  result "AUDIT-WINDOW" "info" "${SINCE} .. ${now} UTC"
  result "AUDIT-EVENTS" "info" "DbConnectAdmin=${admin_events} DbConnect=${connect_events} IAM(us-east-1)=${iam_events} KMS=${kms_events}"
  if [ "${admin_events}" = "0" ] || [ "${iam_events}" = "0" ]; then
    result "AUDIT-E2" "STOP" "DbConnectAdmin or IAM events missing from the event history; do not run again (agent C E2). If the run ended under 15 min ago, wait and repeat."
    exit 1
  fi
  result "AUDIT-E2" "PASS" "DbConnectAdmin and IAM events are in the event history"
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

  local admin_token migrator_token role arn left_roles left_mappings left_schema probe_table
  admin_token="$(make_token owner admin)"
  # FIX-02: the migrator owns every table in the schema, so it drops them
  # (the admin is not a superuser); this needs its mapping, so it runs first.
  if [ "$(run_sql admin "${admin_token}" "SELECT count(*) FROM sys.iam_pg_role_mappings WHERE pg_role_name = '${MIGRATOR_DB_ROLE}'")" != "0" ]; then
    migrator_token="$(make_token migrator user)"
    for probe_table in smoke_items b_probe b_probe2 c_colpriv c_slots c_child c_parent b_digest; do
      run_sql "${MIGRATOR_DB_ROLE}" "${migrator_token}" "DROP TABLE IF EXISTS ${SMOKE_SCHEMA}.${probe_table}"
    done
    migrator_token=""
  fi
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
  local account bucket trail="sujuvast-management-events"
  account="$(aws_admin sts get-caller-identity --query Account --output text)"
  bucket="sujuvast-cloudtrail-${account}-${REGION}"
  say "plan: private S3 bucket ${bucket} (public access blocked, SSE-S3, objects expire"
  say "      after 365 days) and a multi-Region trail ${trail}: management events only"
  say "      (KMS events included), no data events, log file validation on."
  say "      Cost: the first copy of management events is free; S3 storage of the logs"
  say "      is a few cents a month at most."
  need_apply
  WORK_DIR="$(mktemp -d)"
  trap remove_work_dir EXIT
  local trails buckets
  trails="$(aws_admin cloudtrail list-trails --query "length(Trails[?Name=='${trail}'])" --output text)" || fail "trail inventory unavailable"
  buckets="$(aws_admin s3api list-buckets --query "length(Buckets[?Name=='${bucket}'])" --output text)" || fail "bucket inventory unavailable"
  case "${trails}:${buckets}" in
    0:0) ;;
    1:1)
      [ "$(aws_admin cloudtrail get-trail --name "${trail}" --query 'Trail.[S3BucketName,IsMultiRegionTrail,LogFileValidationEnabled]' --output text)" = "${bucket}"$'\tTrue\tTrue' ] || fail "existing trail requires manual review"
      [ "$(aws_admin cloudtrail get-trail-status --name "${trail}" --query IsLogging --output text)" = True ] || fail "existing trail stopped"
      result TRAIL info "already exists; no settings changed; delivery and integrity need verification"
      return ;;
    *) fail "partial or ambiguous deployment; no settings changed" ;;
  esac
  aws_admin s3api create-bucket --bucket "${bucket}" --create-bucket-configuration "LocationConstraint=${REGION}" >/dev/null
  aws_admin s3api put-public-access-block --bucket "${bucket}" --public-access-block-configuration \
    BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
  aws_admin s3api put-bucket-encryption --bucket "${bucket}" --server-side-encryption-configuration \
    '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'
  aws_admin s3api put-bucket-lifecycle-configuration --bucket "${bucket}" --lifecycle-configuration \
    '{"Rules":[{"ID":"expire-logs","Status":"Enabled","Filter":{},"Expiration":{"Days":365}}]}'
  cat > "${WORK_DIR}/bucket-policy.json" <<POLICY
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
  aws_admin s3api put-bucket-policy --bucket "${bucket}" --policy "file://${WORK_DIR}/bucket-policy.json"
  aws_admin cloudtrail create-trail --name "${trail}" --s3-bucket-name "${bucket}" \
      --is-multi-region-trail --enable-log-file-validation --tags-list "Key=project,Value=sujuvast" >/dev/null
  aws_admin cloudtrail start-logging --name "${trail}"
  [ "$(aws_admin cloudtrail get-trail-status --name "${trail}" --query IsLogging --output text)" = True ] || fail "logging unverified"
  result TRAIL PASS "logging enabled; delivery and integrity need verification"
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

# Sourced by test_dsql_dev.sh to test the decision functions: define only.
if [ "${BASH_SOURCE[0]}" != "$0" ]; then return 0; fi

parse_arguments "$@"
case "${COMMAND}" in
  connect-check) cmd_connect_check ;;
  inventory) cmd_inventory ;;
  bootstrap-iam) cmd_bootstrap_iam ;;
  bootstrap-db) cmd_bootstrap_db ;;
  access-checks) cmd_access_checks ;;
  smoke-sql) cmd_smoke_sql ;;
  live04-probes) cmd_live04_probes ;;
  dev-suite) cmd_dev_suite ;;
  after-run) cmd_after_run ;;
  phase0-iam) cmd_phase0_iam ;;
  phase0-iam-remove) cmd_phase0_iam_remove ;;
  phase0-env) cmd_phase0_env ;;
  phase0-run) cmd_phase0_run ;;
  dpu-window) cmd_dpu_window ;;
  state-check) cmd_state_check ;;
  bootstrap-ci) cmd_bootstrap_ci ;;
  bootstrap-ci-remove) cmd_bootstrap_ci_remove ;;
  dpu) cmd_dpu ;;
  rollback) cmd_rollback ;;
  create-trail) cmd_create_trail ;;
  diagnose-network) cmd_diagnose_network ;;
  root-cert) cmd_root_cert ;;
  *) usage ;;
esac

exit "${CHECK_FAILED}"
