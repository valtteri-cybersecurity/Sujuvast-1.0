#!/usr/bin/env bash
# Offline regression tests of dsql_dev.sh (DSQL-LIVE-01R-FIX-01). No AWS call:
# "aws" and "sleep" are stubs on PATH, and no credential is read.
#
#   bash docs/dsql/live/test_dsql_dev.sh [path of dsql_dev.sh]
#
# FIX-01: bootstrap-iam and create-trail set an EXIT trap that removed a
# directory held in a local variable. The trap ran after the function had
# returned, so "set -u" stopped the script with "work: unbound variable"
# (exit 1) and the directory was left behind.
#
# FIX-02: access-checks ran REVOKE/GRANT SELECT on live_smoke.smoke_items as the
# DSQL admin. The table is owned by the migrator and the admin is not a
# superuser, so DSQL answered 42501 and the run stopped. A psql stub models that
# ownership rule, the IAM mappings and the tokens of each identity.

set -euo pipefail
umask 077

SCRIPT="${1:-$(dirname "${BASH_SOURCE[0]}")/dsql_dev.sh}"
FAILURES=0
TEST_ROOT="$(mktemp -d)"
trap 'rm -rf "${TEST_ROOT}"' EXIT

check() {
  # $1 name, $2 0 when the check holds.
  if [ "$2" = "0" ]; then
    printf 'PASS %s\n' "$1"
  else
    printf 'FAIL %s\n' "$1"
    FAILURES=$((FAILURES + 1))
  fi
}

mkdir -p "${TEST_ROOT}/bin" "${TEST_ROOT}/home"

cat > "${TEST_ROOT}/bin/aws" <<'STUB'
#!/usr/bin/env bash
# Answers only what bootstrap-iam and create-trail ask; everything else succeeds silently.
arguments="$*"
if [ "${STUB_MODE}" = "existing" ]; then
  # Rerun: the boundary and both roles exist from an earlier run.
  case "${arguments}" in
    # DSQL-AUTO-01R: the meter role and its boundary, kept in STUB_STATE.
    *"sujuvast-dev-dsql-meter-boundary"*DefaultVersionId*)
      if [ -f "${STUB_STATE}/meter-boundary.json" ]; then echo "v1"; exit 0; fi; exit 254 ;;
    *"iam get-policy-version"*"sujuvast-dev-dsql-meter-boundary"*) cat "${STUB_STATE}/meter-boundary.json"; exit 0 ;;
    *"iam get-policy "*"sujuvast-dev-dsql-meter-boundary"*)
      if [ -f "${STUB_STATE}/meter-boundary.json" ]; then exit 0; fi; exit 254 ;;
    *"iam create-policy"*"sujuvast-dev-dsql-meter-boundary"*)
      for argument in "$@"; do
        case "${argument}" in file://*) cat "${argument#file://}" > "${STUB_STATE}/meter-boundary.json" ;; esac
      done
      exit 0 ;;
    *"iam delete-policy"*"sujuvast-dev-dsql-meter-boundary"*) rm -f "${STUB_STATE}/meter-boundary.json"; exit 0 ;;
    *"iam get-role --role-name sujuvast-dev-dsql-ci-meter"*AssumeRolePolicyDocument*)
      cat "${STUB_STATE}/meter-trust.json"; exit 0 ;;
    *"iam get-role --role-name sujuvast-dev-dsql-ci-meter"*)
      if [ -f "${STUB_STATE}/meter-trust.json" ]; then exit 0; fi
      echo "An error occurred (NoSuchEntity) when calling the GetRole operation" >&2; exit 254 ;;
    *"iam create-role"*"sujuvast-dev-dsql-ci-meter"*|*"iam update-assume-role-policy --role-name sujuvast-dev-dsql-ci-meter"*)
      for argument in "$@"; do
        case "${argument}" in file://*) cat "${argument#file://}" > "${STUB_STATE}/meter-trust.json" ;; esac
      done
      exit 0 ;;
    *"iam list-role-policies --role-name sujuvast-dev-dsql-ci-meter"*) echo "dsql-meter"; exit 0 ;;
    *"iam delete-role --role-name sujuvast-dev-dsql-ci-meter"*) rm -f "${STUB_STATE}/meter-trust.json"; exit 0 ;;
    # DSQL-AUTO-01 bootstrap-ci: the runtime role, its trust and the OIDC provider.
    *"iam get-role --role-name sujuvast-dev-dsql-runtime"*PermissionsBoundary*)
      echo "arn:aws:iam::123456789012:policy/sujuvast-dev/sujuvast-dev-dsql-boundary"; exit 0 ;;
    *"iam get-role --role-name sujuvast-dev-dsql-runtime"*AssumeRolePolicyDocument*)
      if [ -f "${STUB_STATE}/trust_tamper" ]; then echo '{"Statement": []}'; else cat "${STUB_STATE}/trust.json"; fi; exit 0 ;;
    *"iam list-role-policies"*) if [ -f "${STUB_STATE}/extra_inline" ]; then printf 'dsql-connect\tother\n'; else echo "dsql-connect"; fi; exit 0 ;;
    *"iam update-assume-role-policy"*)
      for argument in "$@"; do
        case "${argument}" in file://*) cat "${argument#file://}" > "${STUB_STATE}/trust.json" ;; esac
      done
      exit 0 ;;
    *"iam get-open-id-connect-provider"*ClientIDList*)
      if [ -f "${STUB_STATE}/oidc_foreign_audience" ]; then printf 'sts.amazonaws.com\tother\n'; else echo "sts.amazonaws.com"; fi; exit 0 ;;
    *"iam get-open-id-connect-provider"*)
      if [ -f "${STUB_STATE}/oidc" ]; then exit 0; fi; exit 254 ;;
    *"iam create-open-id-connect-provider"*) touch "${STUB_STATE}/oidc" "${STUB_STATE}/oidc_ours" "${STUB_STATE}/oidc_created"; exit 0 ;;
    *"iam list-open-id-connect-provider-tags"*) if [ -f "${STUB_STATE}/oidc_ours" ]; then echo "dsql-live-01"; fi; exit 0 ;;
    *"iam delete-open-id-connect-provider"*) rm -f "${STUB_STATE}/oidc" "${STUB_STATE}/oidc_ours"; exit 0 ;;
    *"iam get-role --role-name sujuvast-dev-dsql-"*) echo "arn:aws:iam::123456789012:role/sujuvast-dev/x"; exit 0 ;;
    *"iam get-policy "*"DefaultVersionId"*) echo "v1"; exit 0 ;;
    *"iam get-policy "*) exit 0 ;;
    *"iam get-policy-version"*) cat "${TMPDIR}"/tmp.*/boundary.json; exit 0 ;;
    *"iam create-"*) echo "create called on a rerun" >&2; exit 1 ;;
  esac
fi
case "${arguments}" in
  *"sts get-caller-identity"*Account*) echo "123456789012" ;;
  *"sts get-caller-identity"*Arn*) echo "arn:aws:sts::123456789012:assumed-role/AccountFullAccessRole/owner" ;;
  *"dsql get-cluster"*) printf 'ACTIVE\tTrue\tarn:aws:dsql:eu-north-1:123456789012:cluster/abc\n' ;;
  *"iam get-role --role-name sujuvast-dev-dsql-"*)
    echo "An error occurred (NoSuchEntity) when calling the GetRole operation" >&2
    exit 254
    ;;
  *"iam get-role"*) echo "arn:aws:iam::123456789012:role/AccountFullAccessRole" ;;
  *"iam get-policy "*) exit 254 ;;
  *"s3api list-buckets"*|*"cloudtrail list-trails"*)
    if [ -f "${STUB_STATE}/trail_exists" ]; then echo 1; else echo 0; fi ;;
  *"s3api put-"*|*"cloudtrail start-logging"*)
    if [ -f "${STUB_STATE}/trail_exists" ]; then touch "${STUB_STATE}/changed"; exit 1; fi ;;
  *"s3api head-bucket"*) exit 254 ;;
  *"cloudtrail get-trail "*) printf 'sujuvast-cloudtrail-123456789012-eu-north-1\tTrue\tTrue\n' ;;
  *"cloudtrail get-trail-status"*) echo "True" ;;
  *"sts assume-role"*"dsql-runtime"*) printf 'AKRT\tSECRET\tSESSION\n' ;;
  *"sts assume-role"*"dsql-migrator"*) printf 'AKMG\tSECRET\tSESSION\n' ;;
  *"generate-db-connect-admin-auth-token"*) echo "tok-${AWS_ACCESS_KEY_ID:-owner}-admin" ;;
  *"generate-db-connect-auth-token"*) echo "tok-${AWS_ACCESS_KEY_ID:-owner}-user" ;;
  *) : ;;
esac
exit 0
STUB
printf '#!/usr/bin/env bash\nexit 0\n' > "${TEST_ROOT}/bin/sleep"
chmod 700 "${TEST_ROOT}/bin/aws" "${TEST_ROOT}/bin/sleep"

cat > "${TEST_ROOT}/bin/psql" <<'STUB'
#!/usr/bin/env bash
# Models DSQL for access-checks: each identity has its own token, the runtime
# needs its IAM mapping, only the table owner (the migrator) may GRANT or
# REVOKE on live_smoke.smoke_items, and a revoked SELECT gives 42501.
user=""
for word in $1; do
  case "${word}" in user=*) user="${word#user=}" ;; esac
done
shift
expected=""
case "${user}" in
  admin) expected="tok-owner-admin" ;;
  carelog_app) expected="tok-AKRT-user" ;;
  carelog_migrator) expected="tok-AKMG-user" ;;
esac
if [ "${PGPASSWORD}" != "${expected}" ]; then echo "psql: error: FATAL:  28000" >&2; exit 2; fi
if [ "${user}" = "carelog_app" ] && [ ! -f "${STUB_STATE}/mapped" ]; then echo "psql: error: FATAL:  28000" >&2; exit 2; fi
refuse() { echo "ERROR:  42501" >&2; exit 1; }
shape() {
  # FIX-03: DSQL prints a boolean joined with || as true/false (STUB_BOOLS=long,
  # the default, as seen in AWS); "short" gives t/f; the rest are broken answers.
  local value="$1"
  case "${STUB_BOOLS:-long}" in
    long) value="${value//f/false}"; value="${value//t/true}" ;;
    short) ;;
    empty) value="" ;;
    unknown) value="${value//t/yes}" ;;
    upper) value="${value//f/FALSE}"; value="${value//t/TRUE}" ;;
    short_list) value="${value%/*}" ;;
    trailing) value="${value}/" ;;
  esac
  echo "${value}"
}
while [ "$#" -gt 0 ]; do
  if [ "$1" != "-c" ]; then shift; continue; fi
  sql="$2"
  shift 2
  case "${sql}" in
    "DROP TABLE IF EXISTS live_smoke.access_"*)
      if [ -f "${STUB_STATE}/fail_cleanup" ]; then refuse; fi
      rm -f "${STUB_STATE}/revoked" ;;
    "SELECT count(*) FROM pg_catalog.pg_class "*) echo 0 ;;
    "REVOKE SELECT ON live_smoke.access_"*)
      if [ "${user}" != "carelog_migrator" ]; then refuse; fi
      touch "${STUB_STATE}/revoked" ;;
    "GRANT SELECT ON live_smoke.access_"*)
      if [ "${user}" != "carelog_migrator" ] || [ -f "${STUB_STATE}/fail_grant" ]; then refuse; fi
      rm -f "${STUB_STATE}/revoked" ;;
    "AWS IAM REVOKE carelog_app"*) rm -f "${STUB_STATE}/mapped" ;;
    "AWS IAM GRANT carelog_app"*) touch "${STUB_STATE}/mapped" ;;
    "SELECT count(*) FROM live_smoke.access_"*)
      if [ -f "${STUB_STATE}/revoked" ]; then refuse; fi
      echo "0" ;;
    *"sys.iam_pg_role_mappings WHERE (pg_role_name"*)
      if [ -f "${STUB_STATE}/extra" ]; then echo "3|1|1"
      elif [ -f "${STUB_STATE}/mapped" ]; then echo "2|1|1"; else echo "1|0|1"; fi ;;
    *"sys.iam_pg_role_mappings WHERE pg_role_name = 'carelog_app'"*)
      if [ -f "${STUB_STATE}/mapped" ]; then echo "1"; else echo "0"; fi ;;
    *"pg_get_userbyid"*) echo "carelog_migrator" ;;
    *"has_schema_privilege('carelog_migrator', 'live_smoke', 'CREATE')"*) shape "t/f" ;;
    *"has_table_privilege('carelog_app', 'live_smoke.smoke_items', 'SELECT')"*)
      if [ -f "${STUB_STATE}/revoked" ]; then shape "f/t/t/t/f"; else shape "t/t/t/t/f"; fi ;;
    "SELECT 1") echo "1" ;;
    *) : ;;
  esac
done
exit 0
STUB
# shellcheck disable=SC2016  # expanded by the stub process
printf '#!/usr/bin/env bash\nif [ "$4" = "-outform" ]; then echo "-----BEGIN CERTIFICATE-----"; exit 0; fi\necho "sha256 Fingerprint=8E:CD:E6:88:4F:3D:87:B1:12:5B:A3:1A:C3:FC:B1:3D:70:16:DE:7F:57:CC:90:4F:E1:CB:97:C6:AE:98:19:6E"\n' > "${TEST_ROOT}/bin/openssl"
printf '#!/usr/bin/env bash\necho "curl must not be called" >&2\nexit 1\n' > "${TEST_ROOT}/bin/curl"
chmod 700 "${TEST_ROOT}/bin/psql" "${TEST_ROOT}/bin/openssl" "${TEST_ROOT}/bin/curl"
mkdir -p "${TEST_ROOT}/home/.config/sujuvast/dsql" "${TEST_ROOT}/state"
printf -- '-----BEGIN CERTIFICATE-----\n' > "${TEST_ROOT}/home/.config/sujuvast/dsql/AmazonRootCA1.pem"

run_command() {
  # $1 test name; the rest are the arguments of dsql_dev.sh.
  local name="$1" scratch output status leftovers
  # STUB_MODE (global): "new" or "existing" AWS resources.
  shift
  scratch="${TEST_ROOT}/tmp-${name}"
  mkdir -p "${scratch}"
  status=0
  output="$(env -i STUB_MODE="${STUB_MODE}" STUB_STATE="${TEST_ROOT}/state" PATH="${TEST_ROOT}/bin:/usr/bin:/bin" HOME="${TEST_ROOT}/home" TMPDIR="${scratch}" \
    bash "${SCRIPT}" "$@" --cluster-id abc --apply --cloudshell 2>&1)" || status=$?
  check "${name}: exit status 0 (got ${status})" "$([ "${status}" = "0" ]; echo $?)"
  check "${name}: no unbound variable" "$(case "${output}" in *"unbound variable"*) echo 1 ;; *) echo 0 ;; esac)"
  leftovers="$(find "${scratch}" -mindepth 1 | wc -l)"
  check "${name}: temporary policy directory removed (${leftovers} left)" "$([ "${leftovers}" = "0" ]; echo $?)"
}

STUB_MODE="new"
run_command bootstrap-iam bootstrap-iam --event-history-only
run_command create-trail create-trail
touch "${TEST_ROOT}/state/trail_exists"
run_command existing-trail create-trail
check "existing trail and bucket unchanged" "$([ ! -f "${TEST_ROOT}/state/changed" ]; echo $?)"
# FIX-01 item 8: a rerun keeps the existing boundary and roles (no create call).
STUB_MODE="existing"
run_command bootstrap-iam-rerun bootstrap-iam --event-history-only
# Phase 0 roles reuse the existing boundary; same trap and cleanup rules.
run_command phase0-iam phase0-iam --event-history-only

run_case() {
  # $1 name, $2 expected exit status ("0" or "nonzero"), $3 text that must
  # appear, $4 text that must not appear ("" for none); the rest are the
  # arguments of dsql_dev.sh. Uses the database state in TEST_ROOT/state.
  local name="$1" expected="$2" must="$3" must_not="$4" output status
  shift 4
  status=0
  output="$(env -i STUB_MODE="existing" STUB_STATE="${TEST_ROOT}/state" STUB_BOOLS="${STUB_BOOLS}" \
    PATH="${TEST_ROOT}/bin:/usr/bin:/bin" HOME="${TEST_ROOT}/home" TMPDIR="${TEST_ROOT}" \
    bash "${SCRIPT}" "$@" --cluster-id abc --apply --cloudshell --event-history-only 2>&1)" || status=$?
  if [ "${expected}" = "0" ]; then
    check "${name}: exit status 0 (got ${status})" "$([ "${status}" = "0" ]; echo $?)"
  else
    check "${name}: exit status not 0 (got ${status})" "$([ "${status}" != "0" ]; echo $?)"
  fi
  check "${name}: output has '${must}'" "$(case "${output}" in *"${must}"*) echo 0 ;; *) echo 1 ;; esac)"
  if [ -n "${must_not}" ]; then
    check "${name}: output has no '${must_not}'" "$(case "${output}" in *"${must_not}"*) echo 1 ;; *) echo 0 ;; esac)"
  fi
}

reset_state() {
  # The state bootstrap-db leaves: runtime mapped, SELECT granted.
  rm -f "${TEST_ROOT}/state/revoked" "${TEST_ROOT}/state/fail_grant"
  touch "${TEST_ROOT}/state/mapped"
}

restored() {
  # 0 when SELECT is granted again and the runtime mapping is back.
  if [ ! -f "${TEST_ROOT}/state/revoked" ] && [ -f "${TEST_ROOT}/state/mapped" ]; then echo 0; else echo 1; fi
}

# FIX-02: expected 42501 (REVOKE-01) and a full restore. Booleans in the DSQL
# form true/false (FIX-03) unless a case sets STUB_BOOLS.
STUB_BOOLS="long"
reset_state
run_case access-checks 0 "REVOKE-01   PASS" "RESTORE     FAIL" access-checks
check "access-checks: SELECT and mapping restored" "$(restored)"
reset_state
run_case access-checks-restore-line 0 "RESTORE     PASS" "" access-checks
touch "${TEST_ROOT}/state/fail_cleanup"
run_case access-cleanup-failed nonzero "RESTORE     FAIL" "RESTORE     PASS" access-checks
rm -f "${TEST_ROOT}/state/fail_cleanup"
reset_state
touch "${TEST_ROOT}/state/extra"
run_case extra-mapping nonzero "STATE-MAP   FAIL" "STATE-MAP   PASS" state-check
rm -f "${TEST_ROOT}/state/extra"
run_case bad-root nonzero "unsafe certificate path" "" root-cert --root-cert "/tmp/example sslmode=disable"
run_case state-check 0 "STATE-PRIV  PASS" "FAIL" state-check

# Unexpected 42501: the owner cannot grant SELECT back. The run must fail
# and say that the restore is not proven.
reset_state
touch "${TEST_ROOT}/state/fail_grant"
run_case access-checks-grant-fails nonzero "RESTORE     FAIL" "" access-checks

# A state that differs from bootstrap-db stops before any REVOKE.
reset_state
touch "${TEST_ROOT}/state/revoked"
run_case access-checks-bad-state nonzero "STATE-PRIV  FAIL" "REVOKE-01" access-checks
check "access-checks-bad-state: no REVOKE was made" "$([ -f "${TEST_ROOT}/state/revoked" ] && [ -f "${TEST_ROOT}/state/mapped" ]; echo $?)"
run_case state-check-bad-state nonzero "STATE-PRIV  FAIL" "" state-check

# FIX-03: both boolean forms pass; empty, unknown, upper case, short and
# malformed lists fail closed.
reset_state
STUB_BOOLS="short"
run_case state-check-short-bools 0 "STATE-SCHEMA PASS" "FAIL" state-check
for broken in empty unknown upper short_list trailing; do
  STUB_BOOLS="${broken}"
  run_case "state-check-${broken}-bools" nonzero "STATE-PRIV  FAIL" "STATE-PRIV  PASS" state-check
done
STUB_BOOLS="long"
run_case state-check-long-bools 0 "STATE-SCHEMA PASS" "FAIL" state-check

# Decision functions, sourced without running a command.
verdict() {
  # $1 function, the rest its arguments; prints its answer.
  bash -c 'source "$1"; shift; "$@"' verdict "${SCRIPT}" "$@"
}
expect_verdict() {
  # $1 name, $2 expected answer, the rest the call.
  local name="$1" expected="$2" answer
  shift 2
  answer="$(verdict "$@" 2>/dev/null)" || answer="error"
  check "${name}: ${expected} (got ${answer})" "$([ "${answer}" = "${expected}" ]; echo $?)"
}
# Agent C M2: TT-01 judges the SET refusal and the membership apart.
expect_verdict "TT-01 SET 42704 and member true" FAIL tt01_verdict "ERROR:  42704" "t "
expect_verdict "TT-01 SET 42704 and member TRUE text" FAIL tt01_verdict "ERROR:  42704" "true"
expect_verdict "TT-01 SET allowed" FAIL tt01_verdict "OK" "f "
expect_verdict "TT-01 SET empty" FAIL tt01_verdict "" "f "
expect_verdict "TT-01 member empty" FAIL tt01_verdict "ERROR:  42501" ""
expect_verdict "TT-01 member refused 42501" FAIL tt01_verdict "ERROR:  42501" "refused: ERROR:  42501"
expect_verdict "TT-01 SET 42501 and member false" PASS tt01_verdict "ERROR:  42501" "f "
expect_verdict "TT-01 SET 42704 and member false" PASS tt01_verdict "ERROR:  42704" "false"
expect_verdict "TT-01 SET 42501 and no audit role" PASS tt01_verdict "ERROR:  42501" "refused: ERROR:  42704"
expect_verdict "TT-01 unrelated error" FAIL tt01_verdict "ERROR:  08006" "f"
expect_verdict "hidden SQL detail" "unclassified failure" safe_sql_error "unexpected 42501 details"
expect_verdict "TLS error with SQLSTATE" "unclassified failure" safe_sql_error $'TLS failure\nERROR:  42501'
# B-DG-01: every field on its own.
expect_verdict "B-DG-01 expected outcomes" PASS dg01_verdict "OK" "ERROR:  23505" "ERROR:  23514" "ERROR:  22023" "ERROR:  23514"
expect_verdict "B-DG-01 duplicate allowed" RECORDED dg01_verdict "OK" "OK" "ERROR:  23514" "ERROR:  22023" "ERROR:  23514"
expect_verdict "B-DG-01 codes shifted" RECORDED dg01_verdict "OK" "ERROR:  23514" "ERROR:  23505" "ERROR:  22023" "ERROR:  23514"
expect_verdict "B-DG-01 valid refused" RECORDED dg01_verdict "ERROR:  23514" "ERROR:  23505" "ERROR:  23514" "ERROR:  22023" "ERROR:  23514"
# Sourcing defines functions only: no command runs and nothing is printed.
check "sourcing runs no command" "$([ -z "$(bash -c 'source "$1"' verdict "${SCRIPT}" 2>&1)" ]; echo $?)"

# DSQL-AUTO-01 bootstrap-ci: exact subject, no wildcard, fail closed.
ci_reset() {
  rm -f "${TEST_ROOT}/state/oidc" "${TEST_ROOT}/state/oidc_ours" "${TEST_ROOT}/state/oidc_created" \
    "${TEST_ROOT}/state/oidc_foreign_audience" "${TEST_ROOT}/state/extra_inline" \
    "${TEST_ROOT}/state/trust_tamper" "${TEST_ROOT}/state/trust.json" \
    "${TEST_ROOT}/state/meter-boundary.json" "${TEST_ROOT}/state/meter-trust.json"
}
has_in_meter() {
  # 0 when the file $1 of the meter role has the text $2.
  if grep -q -F -- "$2" "${TEST_ROOT}/state/$1" 2>/dev/null; then echo 0; else echo 1; fi
}
has_in_trust() {
  # 0 when the trust file has the text $1.
  if grep -q -F -- "$1" "${TEST_ROOT}/state/trust.json" 2>/dev/null; then echo 0; else echo 1; fi
}
ci_reset
run_case bootstrap-ci 0 "CI-TRUST    PASS" "STOP" bootstrap-ci
check "bootstrap-ci: provider created" "$([ -f "${TEST_ROOT}/state/oidc_created" ]; echo $?)"
check "bootstrap-ci: exact subject" "$(has_in_trust '"token.actions.githubusercontent.com:sub": "repo:valtteri-cybersecurity/CareLog:ref:refs/heads/dsql-ci/run"')"
check "bootstrap-ci: exact audience" "$(has_in_trust '"token.actions.githubusercontent.com:aud": "sts.amazonaws.com"')"
check "bootstrap-ci: owner statement kept" "$(has_in_trust 'OwnerRoleOfThisAccountOnly')"
check "bootstrap-ci: no StringLike" "$([ "$(has_in_trust 'StringLike')" = "1" ]; echo $?)"
check "bootstrap-ci: no wildcard" "$([ "$(has_in_trust '*')" = "1" ]; echo $?)"
check "bootstrap-ci: meter role created" "$(has_in_meter meter-trust.json '"token.actions.githubusercontent.com:sub": "repo:valtteri-cybersecurity/CareLog:ref:refs/heads/dsql-ci/run"')"
check "bootstrap-ci: meter trust has no owner statement" "$([ "$(has_in_meter meter-trust.json 'OwnerRoleOfThisAccountOnly')" = "1" ]; echo $?)"
check "bootstrap-ci: meter boundary denies all but GetMetricStatistics" "$(has_in_meter meter-boundary.json '"NotAction": "cloudwatch:GetMetricStatistics"')"
check "bootstrap-ci: meter boundary has no DbConnect" "$([ "$(has_in_meter meter-boundary.json 'dsql:')" = "1" ]; echo $?)"
rm -f "${TEST_ROOT}/state/oidc_created"
run_case bootstrap-ci-rerun 0 "OIDC provider exists" "STOP" bootstrap-ci
check "bootstrap-ci-rerun: no second provider" "$([ ! -f "${TEST_ROOT}/state/oidc_created" ]; echo $?)"
run_case bootstrap-ci-remove 0 "the OIDC provider made by this script was deleted" "STOP" bootstrap-ci-remove
check "bootstrap-ci-remove: owner only" "$([ "$(has_in_trust 'Federated')" = "1" ]; echo $?)"
check "bootstrap-ci-remove: provider gone" "$([ ! -f "${TEST_ROOT}/state/oidc" ]; echo $?)"
check "bootstrap-ci-remove: meter role and boundary gone" "$([ ! -f "${TEST_ROOT}/state/meter-trust.json" ] && [ ! -f "${TEST_ROOT}/state/meter-boundary.json" ]; echo $?)"
ci_reset
printf '{"Statement": [{"Effect": "Allow", "Action": "*", "Resource": "*"}]}\n' > "${TEST_ROOT}/state/meter-boundary.json"
run_case bootstrap-ci-foreign-meter-boundary nonzero "the meter boundary differs" "CI-METER    PASS" bootstrap-ci
ci_reset
touch "${TEST_ROOT}/state/oidc" "${TEST_ROOT}/state/oidc_foreign_audience"
run_case bootstrap-ci-foreign-provider nonzero "other audiences" "CI-TRUST    PASS" bootstrap-ci
check "bootstrap-ci-foreign-provider: trust unchanged" "$([ ! -f "${TEST_ROOT}/state/trust.json" ]; echo $?)"
ci_reset
touch "${TEST_ROOT}/state/extra_inline"
run_case bootstrap-ci-extra-inline nonzero "not exactly dsql-connect" "CI-TRUST    PASS" bootstrap-ci
check "bootstrap-ci-extra-inline: trust unchanged" "$([ ! -f "${TEST_ROOT}/state/trust.json" ]; echo $?)"
ci_reset
touch "${TEST_ROOT}/state/trust_tamper"
run_case bootstrap-ci-readback nonzero "CI-TRUST    FAIL" "CI-TRUST    PASS" bootstrap-ci
ci_reset
touch "${TEST_ROOT}/state/oidc"
run_case bootstrap-ci-remove-foreign 0 "was not made by this script and stays" "deleted" bootstrap-ci-remove
check "bootstrap-ci-remove-foreign: provider kept" "$([ -f "${TEST_ROOT}/state/oidc" ]; echo $?)"
ci_reset

# DSQL-AUTO-01R: the workflow gate (docs/dsql/live/ci_gate.py) fails closed.
GATE="$(dirname "${SCRIPT}")/ci_gate.py"
gate() {
  # $1 expected (0 or nonzero), $2 name, $3 stdin, the rest the gate arguments.
  local expected="$1" name="$2" input="$3" status=0
  shift 3
  printf '%s' "${input}" | python3 -I "${GATE}" "$@" >/dev/null 2>&1 || status=$?
  if [ "${expected}" = "0" ]; then
    check "gate ${name}: passes (got ${status})" "$([ "${status}" = "0" ]; echo $?)"
  else
    check "gate ${name}: stops (got ${status})" "$([ "${status}" != "0" ]; echo $?)"
  fi
}
NOW=(--run-id 9 --now 2026-12-13T12:00:00Z --max-runs 6 --min-gap-minutes 20)
SELF='{"id": 9, "status": "in_progress", "created_at": "2026-12-13T11:59:00Z", "updated_at": "2026-12-13T11:59:30Z"}'
done_at() { printf '{"id": %s, "status": "completed", "created_at": "2026-12-13T%s:00Z", "updated_at": "2026-12-13T%s:00Z"}' "$1" "$2" "$2"; }
gate 0 "first run of the day" "{\"workflow_runs\": [${SELF}]}" runs "${NOW[@]}"
gate 0 "previous ended 30 min ago" "{\"workflow_runs\": [${SELF}, $(done_at 8 11:30)]}" runs "${NOW[@]}"
gate nonzero "previous ended 5 min ago" "{\"workflow_runs\": [${SELF}, $(done_at 8 11:55)]}" runs "${NOW[@]}"
gate nonzero "another run in progress" "{\"workflow_runs\": [${SELF}, {\"id\": 8, \"status\": \"in_progress\", \"created_at\": \"2026-12-13T11:00:00Z\", \"updated_at\": \"2026-12-13T11:00:00Z\"}]}" runs "${NOW[@]}"
gate nonzero "seventh run of the day" "{\"workflow_runs\": [${SELF}, $(done_at 1 01:00), $(done_at 2 02:00), $(done_at 3 03:00), $(done_at 4 04:00), $(done_at 5 05:00), $(done_at 6 06:00)]}" runs "${NOW[@]}"
gate 0 "yesterday's runs do not count" "{\"workflow_runs\": [${SELF}, {\"id\": 1, \"status\": \"completed\", \"created_at\": \"2026-12-12T23:00:00Z\", \"updated_at\": \"2026-12-12T23:10:00Z\"}]}" runs "${NOW[@]}"
gate nonzero "this run missing" "{\"workflow_runs\": [$(done_at 8 10:00)]}" runs "${NOW[@]}"
gate nonzero "malformed run list" '{"runs": []}' runs "${NOW[@]}"
gate nonzero "malformed time" "{\"workflow_runs\": [{\"id\": 9, \"status\": \"in_progress\", \"created_at\": \"today\", \"updated_at\": \"now\"}]}" runs "${NOW[@]}"
gate nonzero "not JSON" 'curl: (22) 403' runs "${NOW[@]}"
gate nonzero "bad --now" "{\"workflow_runs\": [${SELF}]}" runs --run-id 9 --now "" --max-runs 6
LIMIT=(--limit 2000 --reserve 500 --runtime-runs 0)
gate 0 "no DPU today" '{"Label": "TotalDPU", "Datapoints": []}' dpu "${LIMIT[@]}"
gate 0 "1400 DPU" '{"Label": "TotalDPU", "Datapoints": [{"Sum": 900.0}, {"Sum": 500}]}' dpu "${LIMIT[@]}"
gate nonzero "1600 DPU" '{"Label": "TotalDPU", "Datapoints": [{"Sum": 1600.0}]}' dpu "${LIMIT[@]}"
gate nonzero "other metric" '{"Label": "ReadDPU", "Datapoints": []}' dpu "${LIMIT[@]}"
gate nonzero "negative sum" '{"Label": "TotalDPU", "Datapoints": [{"Sum": -5}]}' dpu "${LIMIT[@]}"
gate nonzero "text sum" '{"Label": "TotalDPU", "Datapoints": [{"Sum": "5"}]}' dpu "${LIMIT[@]}"
gate nonzero "boolean sum" '{"Label": "TotalDPU", "Datapoints": [{"Sum": true}]}' dpu "${LIMIT[@]}"
gate nonzero "no data point list" '{"Label": "TotalDPU"}' dpu "${LIMIT[@]}"
gate nonzero "AWS error text" 'An error occurred (AccessDenied)' dpu "${LIMIT[@]}"
gate nonzero "empty input" '' dpu "${LIMIT[@]}"
# Agent C: no data point after runtime runs today is not zero use.
gate nonzero "no data point after a runtime run" '{"Label": "TotalDPU", "Datapoints": []}' dpu --limit 2000 --reserve 500 --runtime-runs 1
gate 0 "data points after a runtime run" '{"Label": "TotalDPU", "Datapoints": [{"Sum": 40}]}' dpu --limit 2000 --reserve 500 --runtime-runs 1
gate nonzero "dpu without --runtime-runs" '{"Label": "TotalDPU", "Datapoints": []}' dpu --limit 2000 --reserve 500
JOB="Runtime role checks (OIDC, DbConnect only)"
gate_out() {
  # Prints the gate output for stdin $1 and the arguments after it.
  local input="$1"
  shift
  printf '%s' "${input}" | python3 -I "${GATE}" "$@" 2>/dev/null || true
}
check "gate runtime-ran: ran" "$([ "$(gate_out '{"jobs": [{"name": "'"${JOB}"'", "conclusion": "failure"}]}' runtime-ran --job-name "${JOB}")" = "1" ]; echo $?)"
check "gate runtime-ran: skipped" "$([ "$(gate_out '{"jobs": [{"name": "'"${JOB}"'", "conclusion": "skipped"}]}' runtime-ran --job-name "${JOB}")" = "0" ]; echo $?)"
check "gate runtime-ran: gate stopped (no runtime job)" "$([ "$(gate_out '{"jobs": [{"name": "gate", "conclusion": "failure"}]}' runtime-ran --job-name "${JOB}")" = "0" ]; echo $?)"
gate nonzero "runtime-ran malformed" '{"runs": []}' runtime-ran --job-name "${JOB}"
gate nonzero "runtime-ran without --job-name" '{"jobs": []}' runtime-ran
check "gate completed-ids: other completed runs of today only" "$([ "$(gate_out "{\"workflow_runs\": [${SELF}, $(done_at 8 11:30), {\"id\": 1, \"status\": \"completed\", \"created_at\": \"2026-12-12T23:00:00Z\", \"updated_at\": \"2026-12-12T23:10:00Z\"}]}" completed-ids --run-id 9 --now 2026-12-13T12:00:00Z)" = "8" ]; echo $?)"
gate nonzero "completed-ids with a text id" "{\"workflow_runs\": [{\"id\": \"8; rm\", \"status\": \"completed\", \"created_at\": \"2026-12-13T11:00:00Z\", \"updated_at\": \"2026-12-13T11:00:00Z\"}]}" completed-ids --run-id 9 --now 2026-12-13T12:00:00Z

# DSQL-AUTO-01R github_setup.sh: protection keeps existing settings; fail closed.
SETUP="$(dirname "${SCRIPT}")/github_setup.sh"
cat > "${TEST_ROOT}/bin/gh" <<'STUB'
#!/usr/bin/env bash
arguments="$*"
case "${arguments}" in
  *"-X PUT"*)
    branch="$(basename "${arguments%%/protection*}")"
    cat > "${STUB_STATE}/gh-put-${branch}.json"
    # GitHub answers a GET in another shape: booleans become {"enabled": ...}.
    python3 -I -c '
import json
import sys
body = json.load(open(sys.argv[1]))
out = {}
for key in body:
    value = body[key]
    if isinstance(value, bool):
        out[key] = {"enabled": value}
    elif value is not None:
        out[key] = value
print(json.dumps(out))
' "${STUB_STATE}/gh-put-${branch}.json" > "${STUB_STATE}/gh-get-${branch}.json"
    if [ -f "${STUB_STATE}/gh-drop-checks" ]; then
      python3 -I -c '
import json
import sys
body = json.load(open(sys.argv[1]))
body["required_status_checks"] = {"strict": False, "contexts": []}
print(json.dumps(body))
' "${STUB_STATE}/gh-get-${branch}.json" > "${STUB_STATE}/gh-get-${branch}.tmp"
      mv "${STUB_STATE}/gh-get-${branch}.tmp" "${STUB_STATE}/gh-get-${branch}.json"
    fi
    exit 0 ;;
  *"api user"*) echo "pro" ;;
  *"/protection"*)
    branch="$(basename "${arguments%%/protection*}")"
    if [ -f "${STUB_STATE}/gh-get-${branch}.json" ]; then cat "${STUB_STATE}/gh-get-${branch}.json"; exit 0; fi
    case "${GH_PROTECTION:-present}" in
      present) echo '{"required_status_checks": {"strict": true, "contexts": ["Python 3.12 / PostgreSQL 16", "Infrastructure policy and gate checks"]}, "enforce_admins": {"enabled": false}, "required_linear_history": {"enabled": true}, "allow_force_pushes": {"enabled": true}}' ;;
      complete) echo '{"required_status_checks": {"strict": false, "contexts": ["Python 3.12 / PostgreSQL 16", "Infrastructure policy and gate checks"]}, "enforce_admins": {"enabled": true}, "required_pull_request_reviews": {"required_approving_review_count": 0}, "allow_force_pushes": {"enabled": false}, "allow_deletions": {"enabled": false}}' ;;
      none) echo '{"message": "Branch not protected"}'; echo "gh: Branch not protected (HTTP 404)" >&2; exit 1 ;;
      unavailable) echo "gh: Upgrade to GitHub Pro or make this repository public to enable this feature. (HTTP 403)" >&2; exit 1 ;;
      broken) echo "gh: HTTP 500" >&2; exit 1 ;;
    esac ;;
  *) echo "private" ;;
esac
STUB
chmod 700 "${TEST_ROOT}/bin/gh"
setup_case() {
  # $1 name, $2 GH_PROTECTION, $3 expected (0 or nonzero), $4 must appear; the rest the arguments.
  local name="$1" mode="$2" expected="$3" must="$4" output status=0
  shift 4
  rm -f "${TEST_ROOT}"/state/gh-put-*.json "${TEST_ROOT}"/state/gh-get-*.json
  output="$(env -i GH_PROTECTION="${mode}" STUB_STATE="${TEST_ROOT}/state" PATH="${TEST_ROOT}/bin:/usr/bin:/bin" \
    HOME="${TEST_ROOT}/home" TMPDIR="${TEST_ROOT}" bash "${SETUP}" "$@" 2>&1)" || status=$?
  if [ "${expected}" = "0" ]; then
    check "setup ${name}: exit 0 (got ${status})" "$([ "${status}" = "0" ]; echo $?)"
  else
    check "setup ${name}: stops (got ${status})" "$([ "${status}" != "0" ]; echo $?)"
  fi
  check "setup ${name}: output has '${must}'" "$(case "${output}" in *"${must}"*) echo 0 ;; *) echo 1 ;; esac)"
}
put_has() {
  # 0 when the PUT body for branch $1 has the text $2.
  if grep -q -F -- "$2" "${TEST_ROOT}/state/gh-put-$1.json" 2>/dev/null; then echo 0; else echo 1; fi
}
setup_case dry-run present 0 "DRY RUN" protect
check "setup dry-run: no PUT" "$([ ! -f "${TEST_ROOT}/state/gh-put-main.json" ]; echo $?)"
setup_case apply-present present 0 "PROTECT        PASS   development" protect --apply
check "setup apply: required checks kept" "$(put_has main '"contexts": ["Python 3.12 / PostgreSQL 16", "Infrastructure policy and gate checks"]')"
check "setup apply: existing strict kept" "$(put_has main '"strict": true')"
check "setup apply: admins included" "$(put_has main '"enforce_admins": true')"
check "setup apply: no force push" "$(put_has development '"allow_force_pushes": false')"
check "setup apply: no deletion" "$(put_has development '"allow_deletions": false')"
check "setup apply: linear history kept" "$(put_has main '"required_linear_history": true')"
check "setup apply: pull request required" "$(put_has main '"required_pull_request_reviews": {"required_approving_review_count": 0}')"
setup_case apply-none none 0 "PROTECT" protect --apply
check "setup none: exactly the two required checks" "$(put_has main '"required_status_checks": {"contexts": ["Python 3.12 / PostgreSQL 16", "Infrastructure policy and gate checks"], "strict": false}')"
setup_case unavailable unavailable nonzero "not available" protect --apply
check "setup unavailable: no PUT" "$([ ! -f "${TEST_ROOT}/state/gh-put-main.json" ]; echo $?)"
setup_case unreadable broken nonzero "cannot read the protection" protect --apply
setup_case check complete 0 "VERIFY         PASS   development" check
setup_case check-incomplete present nonzero "VERIFY         FAIL   main: run protect --apply" check
setup_case check-unprotected none nonzero "VERIFY         FAIL   main: not protected" check
touch "${TEST_ROOT}/state/gh-drop-checks"
setup_case apply-checks-lost none nonzero "read back is incomplete" protect --apply
rm -f "${TEST_ROOT}/state/gh-drop-checks"

# Agent C M1 and L1 (phase0-run): a fake bundle with a stub venv python.
BUNDLE="${TEST_ROOT}/bundle"
mkdir -p "${BUNDLE}/docs/dsql/phase0" "${TEST_ROOT}/home/.venv-dsql/bin"
cp "${SCRIPT}" "${BUNDLE}/dsql_dev.sh"
printf 'print("not run")\n' > "${BUNDLE}/docs/dsql/phase0/run_probes.py"
printf '#!/usr/bin/env bash\necho "PYTHON_CALLED $*"\n' > "${TEST_ROOT}/home/.venv-dsql/bin/python"
chmod 700 "${TEST_ROOT}/home/.venv-dsql/bin/python"

run_phase0() {
  # $1 name, $2 expected exit ("0" or "nonzero"), $3 must appear, $4 must not
  # appear; the rest go to phase0-run after the fixed options.
  local name="$1" expected="$2" must="$3" must_not="$4" output status
  shift 4
  status=0
  output="$(env -i STUB_MODE="existing" STUB_STATE="${TEST_ROOT}/state" PATH="${TEST_ROOT}/bin:/usr/bin:/bin" \
    HOME="${TEST_ROOT}/home" TMPDIR="${TEST_ROOT}" AWS_EXECUTION_ENV="CloudShell" \
    bash "${BUNDLE}/dsql_dev.sh" phase0-run --cluster-id abc --account 123456789012 "$@" 2>&1)" || status=$?
  if [ "${expected}" = "0" ]; then
    check "${name}: exit status 0 (got ${status})" "$([ "${status}" = "0" ]; echo $?)"
  else
    check "${name}: exit status not 0 (got ${status})" "$([ "${status}" != "0" ]; echo $?)"
  fi
  check "${name}: output has '${must}'" "$(case "${output}" in *"${must}"*) echo 0 ;; *) echo 1 ;; esac)"
  check "${name}: output has no '${must_not}'" "$(case "${output}" in *"${must_not}"*) echo 1 ;; *) echo 0 ;; esac)"
}

run_phase0 phase0-run-endpoint nonzero "phase0-run allows only" "PYTHON_CALLED" --event-history-only -- --endpoint x
run_phase0 phase0-run-account nonzero "phase0-run allows only" "PYTHON_CALLED" --event-history-only -- --confirm-account 1
run_phase0 phase0-run-flag nonzero "phase0-run allows only" "PYTHON_CALLED" --event-history-only -- --phase P1C --manual-o1
run_phase0 phase0-run-no-value nonzero "has no value" "PYTHON_CALLED" --event-history-only -- --phase
run_phase0 phase0-run-no-trail nonzero "no logging multi-Region" "PYTHON_CALLED" -- --phase P1C --suite calibration
run_phase0 phase0-run-ok 0 "AUDIT: event history only (synthetic)" "STOP" --event-history-only -- --phase P1C --suite calibration
run_phase0 phase0-run-args 0 "--cloudshell --region eu-north-1 --endpoint abc.dsql.eu-north-1.on.aws" "--manual-o1" --event-history-only -- --phase P1C --suite calibration

if [ "${FAILURES}" != "0" ]; then
  printf '%s check(s) failed\n' "${FAILURES}"
  exit 1
fi
printf 'all checks passed\n'
