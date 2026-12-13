#!/usr/bin/env bash
# DSQL-LIVE-01: operator script for the Sujuvast Aurora DSQL development cluster.
#
# Owner: agent A (AWS configuration, network, IAM, TLS, cost). Run by the owner
# on the workstation, outside the agent sandbox. Every command is read-only
# unless it is given --apply. Nothing creates a billed resource: IAM roles and
# managed policies are free, the cluster already exists.
#
# Usage:
#   docs/dsql/live/dsql_dev.sh COMMAND --cluster-id ID [--apply] [options]
#
# Commands:
#   diagnose-network   TCP/TLS path to the endpoint, with controls (no AWS call)
#   inventory          read-only AWS state: identity, cluster, policy, budgets, roles
#   root-cert          download Amazon Root CA 1 and check its SHA-256 fingerprint
#   bootstrap-iam      IAM boundary, runtime and migrator roles, CLI profiles (--apply)
#   bootstrap-db       database roles, IAM mappings, synthetic schema (--apply)
#   access-checks      IAM and privilege negative tests on the cluster (--apply)
#   dpu                TotalDPU of the cluster from CloudWatch (free API)
#   rollback           remove everything bootstrap-iam and bootstrap-db made (--apply)
#
# Secrets: tokens and credentials only live in shell variables and in the
# PGPASSWORD of one psql child process. They are never printed, written to a
# file or given as a command line argument. Never run this script with "bash -x".

set -euo pipefail
umask 077

REGION="eu-north-1"
ADMIN_PROFILE="sujuvast-dev"
RUNTIME_PROFILE="sujuvast-dev-runtime"
MIGRATOR_PROFILE="sujuvast-dev-migrator"
IAM_PATH="/sujuvast-dev/"
BOUNDARY_NAME="sujuvast-dev-dsql-boundary"
RUNTIME_ROLE="sujuvast-dev-dsql-runtime"
MIGRATOR_ROLE="sujuvast-dev-dsql-migrator"
RUNTIME_DB_ROLE="carelog_app"
MIGRATOR_DB_ROLE="carelog_migrator"
SMOKE_SCHEMA="live_smoke"
ROLE_SESSION_SECONDS="3600"
ROOT_CERT_URL="https://www.amazontrust.com/repository/AmazonRootCA1.pem"
ROOT_CERT_SHA256="8E:CD:E6:88:4F:3D:87:B1:12:5B:A3:1A:C3:FC:B1:3D:70:16:DE:7F:57:CC:90:4F:E1:CB:97:C6:AE:98:19:6E"
ROOT_CERT_DEFAULT="${HOME}/.config/sujuvast/dsql/AmazonRootCA1.pem"
TCP_TIMEOUT_SECONDS="6"
# shellcheck disable=SC2054  # the commas belong to the AWS CLI tag syntax
TAGS=(Key=project,Value=sujuvast Key=environment,Value=dev Key=managed-by,Value=dsql-live-01)

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

COMMAND=""
CLUSTER_ID="${SUJUVAST_DSQL_CLUSTER_ID:-}"
APPLY="no"
ROOT_CERT="${ROOT_CERT_DEFAULT}"
HOURS="24"
THIRD_PARTY="yes"

say() { printf '%s\n' "$*"; }
fail() { printf 'STOP: %s\n' "$*" >&2; exit 2; }
result() { printf '%-10s %-8s %s\n' "$1" "$2" "$3"; }

usage() {
  sed -n '2,23p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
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
      -h|--help) usage ;;
      *) fail "unknown option $1" ;;
    esac
  done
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

aws_admin() { aws --profile "${ADMIN_PROFILE}" --region "${REGION}" "$@"; }

tcp_probe() {
  # Prints OPEN or CLOSED for host $1 port $2. Uses no third program.
  if timeout "${TCP_TIMEOUT_SECONDS}" bash -c "exec 3<>/dev/tcp/$1/$2" 2>/dev/null; then
    echo "OPEN"
  else
    echo "CLOSED"
  fi
}

# ---------------------------------------------------------------- network

cmd_diagnose_network() {
  check_cluster_id
  say "== DNS"
  local ipv4 ipv6 address
  ipv4="$(getent ahostsv4 "${ENDPOINT}" | awk '{print $1}' | sort -u | tr '\n' ' ' || true)"
  ipv6="$(getent ahostsv6 "${ENDPOINT}" | awk '{print $1}' | grep ':' | grep -v '^::ffff:' | sort -u | tr '\n' ' ' || true)"
  result "DNS-A" "info" "${ipv4:-none}"
  result "DNS-AAAA" "info" "${ipv6:-none}"
  if [ -z "${ipv4}" ] && [ -z "${ipv6}" ]; then fail "the endpoint does not resolve"; fi

  say "== Local routing and proxies (names only)"
  for address in ${ipv4}; do
    result "ROUTE" "info" "$(ip route get "${address}" 2>/dev/null | head -1)"
  done
  result "TUNNELS" "info" "$(ip -brief link 2>/dev/null | awk '{print $1}' | grep -E '^(tun|tap|wg|ppp|tailscale|zt|nordlynx|proton)' | tr '\n' ' ' || true)"
  result "PROXYVARS" "info" "$(compgen -e | grep -i -E '^(https?|all|no)_proxy$' | tr '\n' ' ' || true)"

  say "== TCP to the endpoint"
  local endpoint_443 endpoint_5432
  endpoint_443="$(tcp_probe "${ENDPOINT}" 443)"
  endpoint_5432="$(tcp_probe "${ENDPOINT}" 5432)"
  result "EP-443" "${endpoint_443}" "${ENDPOINT}:443"
  result "EP-5432" "${endpoint_5432}" "${ENDPOINT}:5432"
  for address in ${ipv6}; do
    result "EP6-5432" "$(tcp_probe "${address}" 5432)" "[${address}]:5432"
  done

  local control_5432="SKIPPED" control_443="SKIPPED" control_5433="SKIPPED"
  if [ "${THIRD_PARTY}" = "yes" ]; then
    say "== Control: portquiz.net answers on every TCP port (sends only a TCP handshake)"
    control_443="$(tcp_probe portquiz.net 443)"
    control_5432="$(tcp_probe portquiz.net 5432)"
    control_5433="$(tcp_probe portquiz.net 5433)"
    result "CTRL-443" "${control_443}" "portquiz.net:443"
    result "CTRL-5432" "${control_5432}" "portquiz.net:5432"
    result "CTRL-5433" "${control_5433}" "portquiz.net:5433"
  fi

  if [ "${endpoint_5432}" = "OPEN" ]; then
    say "== TLS (PostgreSQL SSLRequest, SNI and host name verification)"
    if [ -f "${ROOT_CERT}" ]; then
      local tls_output verify_line
      tls_output="$(timeout 15 openssl s_client -starttls postgres -connect "${ENDPOINT}:5432" \
        -servername "${ENDPOINT}" -verify_hostname "${ENDPOINT}" -CAfile "${ROOT_CERT}" \
        -verify_return_error -brief </dev/null 2>&1 || true)"
      verify_line="$(printf '%s\n' "${tls_output}" | grep -E 'Verification|Protocol version|Peer certificate|verify error' | tr '\n' ';')"
      result "TLS-01" "info" "${verify_line:-no TLS answer}"
      tls_output="$(timeout 15 openssl s_client -starttls postgres -connect "${ENDPOINT}:5432" \
        -servername "${ENDPOINT}" -verify_hostname "wrong.${ENDPOINT}" -CAfile "${ROOT_CERT}" \
        -verify_return_error -brief </dev/null 2>&1 || true)"
      if printf '%s\n' "${tls_output}" | grep -q 'Verification: OK'; then
        result "TLS-HOST" "FAIL" "a wrong host name was accepted"
      else
        result "TLS-HOST" "PASS" "a wrong host name is refused"
      fi
    else
      result "TLS-01" "SKIPPED" "run root-cert first"
    fi
  fi

  say "== Interpretation"
  if [ "${endpoint_5432}" = "OPEN" ]; then
    say "Port 5432 is reachable: the network path works from this machine."
  elif [ "${endpoint_443}" = "CLOSED" ]; then
    say "Neither 443 nor 5432 of the endpoint answers: check DNS, routing or a VPN first."
  elif [ "${control_5432}" = "CLOSED" ] && [ "${control_443}" = "OPEN" ]; then
    say "ROOT CAUSE (network): outgoing TCP 5432 is blocked on this network path for every"
    say "destination (router, ISP or a local firewall). Not AWS. Check the router's firewall /"
    say "'security' feature and the ISP; compare from another network (for example a phone hotspot)."
  elif [ "${control_5432}" = "OPEN" ]; then
    say "ROOT CAUSE (endpoint side): other hosts answer on 5432, the DSQL endpoint does not."
    say "Check the cluster resource policy (inventory: CLUSTER-POLICY) for a public access block,"
    say "and the route of the endpoint address above."
  else
    say "Inconclusive: run again without --no-third-party, or from another network."
  fi
}

# ---------------------------------------------------------------- inventory

cmd_inventory() {
  check_cluster_id
  result "CLI" "info" "$(aws --version 2>&1)"
  result "LOGIN" "info" "login_session in profile: $(aws configure get login_session --profile "${ADMIN_PROFILE}" >/dev/null 2>&1 && echo yes || echo no)"
  if [ -x .venv/bin/python ]; then
    result "BOTOCORE" "info" "$(.venv/bin/python -I -c 'import botocore; print(botocore.__version__)' 2>&1)"
    # Can botocore itself read the aws login credentials? Prints only a type name.
    result "BOTO-LOGIN" "info" "$(.venv/bin/python -I -c 'import botocore.session; s = botocore.session.Session(profile="'"${ADMIN_PROFILE}"'"); c = s.get_credentials(); print(type(c).__name__, getattr(c, "method", ""))' 2>&1 | tail -1)"
  fi
  result "IDENTITY" "info" "$(aws_admin sts get-caller-identity --query '[Account,Arn]' --output text)"
  result "CLUSTER" "info" "$(aws_admin dsql get-cluster --identifier "${CLUSTER_ID}" --query '[status,deletionProtectionEnabled,arn]' --output text)"
  result "ENCRYPT" "info" "$(aws_admin dsql get-cluster --identifier "${CLUSTER_ID}" --query 'encryptionDetails.[encryptionType,encryptionStatus]' --output text 2>&1)"
  local policy
  if policy="$(aws_admin dsql get-cluster-policy --identifier "${CLUSTER_ID}" --query policy --output text 2>&1)"; then
    result "CLUSTER-POLICY" "info" "${policy}"
  else
    result "CLUSTER-POLICY" "info" "none or not readable: $(printf '%s' "${policy}" | tail -1)"
  fi
  result "TAGS" "info" "$(aws_admin dsql list-tags-for-resource --resource-arn "$(aws_admin dsql get-cluster --identifier "${CLUSTER_ID}" --query arn --output text)" --query tags --output json | tr -d '\n ')"
  result "CLUSTERS" "info" "$(aws_admin dsql list-clusters --query 'clusters[].identifier' --output text)"
  local account
  account="$(aws_admin sts get-caller-identity --query Account --output text)"
  result "BUDGETS" "info" "$(aws_admin budgets describe-budgets --account-id "${account}" --query 'Budgets[].[BudgetName,BudgetLimit.Amount,BudgetLimit.Unit]' --output text 2>&1 | tr '\n' ';')"
  # DSQL-COST-01 condition 5 (agent C): a management-event trail must log KMS and
  # DbConnectAdmin; data events stay off. Read-only, no billed call.
  result "TRAILS" "info" "$(aws_admin cloudtrail describe-trails --query 'trailList[].[Name,IsMultiRegionTrail,HomeRegion]' --output text 2>&1 | tr '\n' ';')"
  result "EVENT-HIST" "info" "last DbConnectAdmin events (90-day event history, free): $(aws_admin cloudtrail lookup-events --lookup-attributes AttributeKey=EventName,AttributeValue=DbConnectAdmin --max-results 5 --query 'Events[].EventTime' --output text 2>&1 | tr '\n' ' ')"
  result "IAM-ROLES" "info" "$(aws_admin iam list-roles --path-prefix "${IAM_PATH}" --query 'Roles[].RoleName' --output text)"
  result "ACCESS-KEYS" "info" "users with access keys are not listed here; this script never creates one"
  for profile in "${RUNTIME_PROFILE}" "${MIGRATOR_PROFILE}"; do
    if aws --profile "${profile}" --region "${REGION}" sts get-caller-identity --query Arn --output text >/dev/null 2>&1; then
      result "PROFILE" "OK" "${profile} can assume its role"
    else
      result "PROFILE" "info" "${profile} not usable yet (run bootstrap-iam)"
    fi
  done
}

# ---------------------------------------------------------------- root certificate

cmd_root_cert() {
  local directory fingerprint
  directory="$(dirname "${ROOT_CERT}")"
  case "${ROOT_CERT}" in /*) ;; *) fail "--root-cert must be an absolute path" ;; esac
  mkdir -p "${directory}"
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
  result "ROOT-CERT" "PASS" "${ROOT_CERT} (Amazon Root CA 1, SHA-256 checked)"
}

# ---------------------------------------------------------------- IAM

render_policy() {
  # $1 template, $2 output file. The values are ARNs and an account id.
  sed -e "s|CLUSTER_ARN|${CLUSTER_ARN}|g" \
      -e "s|TRUSTED_PRINCIPAL_ARN|${TRUSTED_PRINCIPAL_ARN}|g" \
      -e "s|ACCOUNT_ID|${ACCOUNT_ID}|g" "$1" > "$2"
}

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

  # The trusted principal is the role (or user) of the current owner login,
  # never the account root and never a session ARN.
  caller_arn="$(aws_admin sts get-caller-identity --query Arn --output text)"
  kind="$(printf '%s' "${caller_arn}" | cut -d: -f6 | cut -d/ -f1)"
  name="$(printf '%s' "${caller_arn}" | cut -d: -f6 | cut -d/ -f2)"
  case "${kind}" in
    assumed-role) TRUSTED_PRINCIPAL_ARN="$(aws_admin iam get-role --role-name "${name}" --query Role.Arn --output text)" ;;
    user) TRUSTED_PRINCIPAL_ARN="${caller_arn}" ;;
    *) fail "the AWS root user or an unknown identity type cannot be the trusted principal" ;;
  esac
  case "${name}" in
    "${RUNTIME_ROLE}"|"${MIGRATOR_ROLE}") fail "run this with the owner profile ${ADMIN_PROFILE}" ;;
  esac
}

ensure_role() {
  # $1 role name, $2 rendered trust file, $3 rendered connect file, $4 description
  local error
  if aws_admin iam get-role --role-name "$1" >/dev/null 2>&1; then
    say "role $1 exists: trust, boundary and inline policy are set again"
    aws_admin iam update-assume-role-policy --role-name "$1" --policy-document "file://$2"
    aws_admin iam put-role-permissions-boundary --role-name "$1" --permissions-boundary "${BOUNDARY_ARN}"
  else
    error="$(aws_admin iam get-role --role-name "$1" 2>&1 >/dev/null || true)"
    case "${error}" in *NoSuchEntity*) ;; *) fail "cannot read role $1" ;; esac
    aws_admin iam create-role --path "${IAM_PATH}" --role-name "$1" \
      --assume-role-policy-document "file://$2" --permissions-boundary "${BOUNDARY_ARN}" \
      --max-session-duration "${ROLE_SESSION_SECONDS}" --description "$4" --tags "${TAGS[@]}" >/dev/null
    say "role $1 created"
  fi
  aws_admin iam put-role-policy --role-name "$1" --policy-name dsql-connect --policy-document "file://$3"
  if [ -n "$(aws_admin iam list-attached-role-policies --role-name "$1" --query 'AttachedPolicies[].PolicyArn' --output text)" ]; then
    fail "role $1 has attached managed policies; remove them (only the inline dsql-connect is allowed)"
  fi
}

ensure_profile() {
  # $1 profile, $2 role ARN. Writes ~/.aws/config only (no secret).
  aws configure set role_arn "$2" --profile "$1"
  aws configure set source_profile "${ADMIN_PROFILE}" --profile "$1"
  aws configure set region "${REGION}" --profile "$1"
  aws configure set duration_seconds "${ROLE_SESSION_SECONDS}" --profile "$1"
  aws configure set role_session_name "$1" --profile "$1"
}

cmd_bootstrap_iam() {
  resolve_account_and_cluster
  say "account ${ACCOUNT_ID}, cluster ${CLUSTER_ARN}"
  say "trusted principal ${TRUSTED_PRINCIPAL_ARN}"
  say "plan: boundary ${BOUNDARY_ARN}; roles ${RUNTIME_ROLE_ARN} and ${MIGRATOR_ROLE_ARN}"
  say "      (dsql:DbConnect on this cluster only, DbConnectAdmin denied, 1 h sessions);"
  say "      CLI profiles ${RUNTIME_PROFILE} and ${MIGRATOR_PROFILE}. No access key, no billed resource."
  need_apply

  local work
  work="$(mktemp -d)"
  trap 'rm -rf "${work}"' EXIT
  render_policy "${SCRIPT_DIR}/iam/boundary.json" "${work}/boundary.json"
  render_policy "${SCRIPT_DIR}/iam/connect.json" "${work}/connect.json"
  render_policy "${SCRIPT_DIR}/iam/trust.json" "${work}/trust.json"

  if aws_admin iam get-policy --policy-arn "${BOUNDARY_ARN}" >/dev/null 2>&1; then
    local version current wanted
    version="$(aws_admin iam get-policy --policy-arn "${BOUNDARY_ARN}" --query Policy.DefaultVersionId --output text)"
    current="$(aws_admin iam get-policy-version --policy-arn "${BOUNDARY_ARN}" --version-id "${version}" --query PolicyVersion.Document --output json | python3 -I -c 'import json,sys; print(json.dumps(json.load(sys.stdin), sort_keys=True))')"
    wanted="$(python3 -I -c 'import json,sys; print(json.dumps(json.load(open(sys.argv[1])), sort_keys=True))' "${work}/boundary.json")"
    if [ "${current}" != "${wanted}" ]; then
      fail "the boundary policy differs from iam/boundary.json; review it by hand"
    fi
    say "boundary exists and matches"
  else
    aws_admin iam create-policy --path "${IAM_PATH}" --policy-name "${BOUNDARY_NAME}" \
      --policy-document "file://${work}/boundary.json" --tags "${TAGS[@]}" >/dev/null
    say "boundary created"
  fi

  ensure_role "${RUNTIME_ROLE}" "${work}/trust.json" "${work}/connect.json" "Sujuvast dev runtime: DbConnect as carelog_app"
  ensure_role "${MIGRATOR_ROLE}" "${work}/trust.json" "${work}/connect.json" "Sujuvast dev migrator: DbConnect as carelog_migrator"
  ensure_profile "${RUNTIME_PROFILE}" "${RUNTIME_ROLE_ARN}"
  ensure_profile "${MIGRATOR_PROFILE}" "${MIGRATOR_ROLE_ARN}"

  say "waiting 10 s for IAM propagation"
  sleep 10
  for profile in "${RUNTIME_PROFILE}" "${MIGRATOR_PROFILE}"; do
    if aws --profile "${profile}" sts get-caller-identity --query Arn --output text >/dev/null 2>&1; then
      result "ASSUME" "PASS" "${profile}"
    else
      result "ASSUME" "FAIL" "${profile} cannot assume its role (see README: aws login and source_profile)"
    fi
  done
}

# ---------------------------------------------------------------- database

make_token() {
  # $1 profile, $2 "admin" or "user". Prints the token to stdout only.
  if [ "$2" = "admin" ]; then
    aws --profile "$1" --region "${REGION}" dsql generate-db-connect-admin-auth-token \
      --hostname "${ENDPOINT}" --expires-in 900
  else
    aws --profile "$1" --region "${REGION}" dsql generate-db-connect-auth-token \
      --hostname "${ENDPOINT}" --expires-in 900
  fi
}

run_sql() {
  # $1 database user, $2 token, $3 one SQL statement (its own transaction).
  PGPASSWORD="$2" psql "host=${ENDPOINT} port=5432 dbname=postgres user=$1 sslmode=verify-full sslrootcert=${ROOT_CERT} connect_timeout=10 gssencmode=disable" \
    -X -q -A -t -v ON_ERROR_STOP=1 -c "$3"
}

try_sql() {
  # Like run_sql, but prints OK or the SQLSTATE class of the refusal.
  local output
  if output="$(PGPASSWORD="$2" psql "host=${ENDPOINT} port=5432 dbname=postgres user=$1 sslmode=verify-full sslrootcert=${ROOT_CERT} connect_timeout=10 gssencmode=disable" \
      -X -q -A -t -v ON_ERROR_STOP=1 -v VERBOSITY=sqlstate -c "$3" 2>&1)"; then
    echo "OK"
  else
    printf '%s\n' "${output}" | tail -1 | cut -c1-80
  fi
}

prepare_database_access() {
  resolve_account_and_cluster
  refuse_libpq_variables
  if [ ! -f "${ROOT_CERT}" ]; then fail "run root-cert first"; fi
}

cmd_bootstrap_db() {
  prepare_database_access
  say "plan on ${ENDPOINT}: roles ${RUNTIME_DB_ROLE} and ${MIGRATOR_DB_ROLE} (LOGIN, no other attribute),"
  say "      AWS IAM GRANT to ${RUNTIME_ROLE_ARN} and ${MIGRATOR_ROLE_ARN},"
  say "      schema ${SMOKE_SCHEMA} (no PUBLIC access), table ${SMOKE_SCHEMA}.smoke_items owned by the migrator,"
  say "      DML only for the runtime. Synthetic data only."
  need_apply

  local admin_token migrator_token role arn count
  admin_token="$(make_token "${ADMIN_PROFILE}" admin)"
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
  migrator_token="$(make_token "${MIGRATOR_PROFILE}" user)"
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

  # admin_token is global on purpose: the EXIT trap below still needs it.
  local runtime_token migrator_token wrong_token outcome
  runtime_token="$(make_token "${RUNTIME_PROFILE}" user)"
  outcome="$(try_sql "${RUNTIME_DB_ROLE}" "${runtime_token}" "SELECT 1")"
  if [ "${outcome}" != "OK" ]; then fail "control: the runtime role cannot connect (${outcome})"; fi
  result "CTRL" "PASS" "runtime connects as ${RUNTIME_DB_ROLE}"

  # The runtime IAM role can sign an admin token locally, but IAM must refuse it.
  wrong_token="$(make_token "${RUNTIME_PROFILE}" admin)"
  outcome="$(try_sql admin "${wrong_token}" "SELECT 1")"
  if [ "${outcome}" = "OK" ]; then result "IAM-01" "FAIL" "runtime role connected as admin"; else result "IAM-01" "PASS" "runtime role cannot connect as admin"; fi
  outcome="$(try_sql "${MIGRATOR_DB_ROLE}" "${runtime_token}" "SELECT 1")"
  if [ "${outcome}" = "OK" ]; then result "IAM-02" "FAIL" "runtime role connected as ${MIGRATOR_DB_ROLE}"; else result "IAM-02" "PASS" "runtime role cannot use the migrator database role"; fi
  migrator_token="$(make_token "${MIGRATOR_PROFILE}" user)"
  outcome="$(try_sql "${RUNTIME_DB_ROLE}" "${migrator_token}" "SELECT 1")"
  if [ "${outcome}" = "OK" ]; then result "IAM-03" "FAIL" "migrator role connected as ${RUNTIME_DB_ROLE}"; else result "IAM-03" "PASS" "migrator role cannot use the runtime database role"; fi
  outcome="$(try_sql "${RUNTIME_DB_ROLE}" "${runtime_token}X" "SELECT 1")"
  if [ "${outcome}" = "OK" ]; then result "IAM-04" "FAIL" "a changed token was accepted"; else result "IAM-04" "PASS" "a changed token is refused"; fi
  wrong_token=""

  admin_token="$(make_token "${ADMIN_PROFILE}" admin)"
  restore() {
    run_sql admin "${admin_token}" "GRANT SELECT ON ${SMOKE_SCHEMA}.smoke_items TO ${RUNTIME_DB_ROLE}" >/dev/null 2>&1 || true
    if [ "$(run_sql admin "${admin_token}" "SELECT count(*) FROM sys.iam_pg_role_mappings WHERE pg_role_name = '${RUNTIME_DB_ROLE}'" 2>/dev/null)" = "0" ]; then
      run_sql admin "${admin_token}" "AWS IAM GRANT ${RUNTIME_DB_ROLE} TO '${RUNTIME_ROLE_ARN}'" >/dev/null 2>&1 \
        || say "RESTORE FAILED: run bootstrap-db --apply again"
    fi
  }
  trap restore EXIT INT TERM

  run_sql admin "${admin_token}" "REVOKE SELECT ON ${SMOKE_SCHEMA}.smoke_items FROM ${RUNTIME_DB_ROLE}"
  outcome="$(try_sql "${RUNTIME_DB_ROLE}" "${runtime_token}" "SELECT count(*) FROM ${SMOKE_SCHEMA}.smoke_items")"
  case "${outcome}" in *42501*) result "REVOKE-01" "PASS" "SELECT refused after REVOKE (42501)" ;; OK) result "REVOKE-01" "FAIL" "SELECT still allowed after REVOKE" ;; *) result "REVOKE-01" "RECORDED" "${outcome}" ;; esac
  run_sql admin "${admin_token}" "GRANT SELECT ON ${SMOKE_SCHEMA}.smoke_items TO ${RUNTIME_DB_ROLE}"

  run_sql admin "${admin_token}" "AWS IAM REVOKE ${RUNTIME_DB_ROLE} FROM '${RUNTIME_ROLE_ARN}'"
  runtime_token="$(make_token "${RUNTIME_PROFILE}" user)"
  outcome="$(try_sql "${RUNTIME_DB_ROLE}" "${runtime_token}" "SELECT 1")"
  if [ "${outcome}" = "OK" ]; then result "REVOKE-02" "FAIL" "new connection allowed after AWS IAM REVOKE"; else result "REVOKE-02" "PASS" "new connection refused after AWS IAM REVOKE"; fi
  run_sql admin "${admin_token}" "AWS IAM GRANT ${RUNTIME_DB_ROLE} TO '${RUNTIME_ROLE_ARN}'"
  runtime_token="$(make_token "${RUNTIME_PROFILE}" user)"
  outcome="$(try_sql "${RUNTIME_DB_ROLE}" "${runtime_token}" "SELECT 1")"
  result "RESTORED" "$( [ "${outcome}" = "OK" ] && echo PASS || echo FAIL )" "runtime mapping restored"
  say "Open-connection behaviour after a revoke is phase 0 evidence (RV probes); C-15 stays a BLOCKER."
  runtime_token=""; migrator_token=""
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

  local admin_token role arn
  admin_token="$(make_token "${ADMIN_PROFILE}" admin)"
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

  # Proof from the catalog: no smoke role and no mapping is left, so the names
  # can never serve two purposes once the business baseline creates its roles.
  local left_roles left_mappings left_schema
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
  say "Remove the [profile ${RUNTIME_PROFILE}] and [profile ${MIGRATOR_PROFILE}] sections from ~/.aws/config by hand."
}

# ---------------------------------------------------------------- main

parse_arguments "$@"
case "${COMMAND}" in
  diagnose-network) cmd_diagnose_network ;;
  inventory) cmd_inventory ;;
  root-cert) cmd_root_cert ;;
  bootstrap-iam) cmd_bootstrap_iam ;;
  bootstrap-db) cmd_bootstrap_db ;;
  access-checks) cmd_access_checks ;;
  dpu) cmd_dpu ;;
  rollback) cmd_rollback ;;
  *) usage ;;
esac
