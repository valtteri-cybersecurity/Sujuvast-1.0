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
  *"s3api head-bucket"*) exit 254 ;;
  *"cloudtrail get-trail "*) exit 254 ;;
  *"cloudtrail get-trail-status"*) echo "True" ;;
  *) : ;;
esac
exit 0
STUB
printf '#!/usr/bin/env bash\nexit 0\n' > "${TEST_ROOT}/bin/sleep"
chmod 700 "${TEST_ROOT}/bin/aws" "${TEST_ROOT}/bin/sleep"

run_command() {
  # $1 test name; the rest are the arguments of dsql_dev.sh.
  local name="$1" scratch output status leftovers
  # STUB_MODE (global): "new" or "existing" AWS resources.
  shift
  scratch="${TEST_ROOT}/tmp-${name}"
  mkdir -p "${scratch}"
  status=0
  output="$(env -i STUB_MODE="${STUB_MODE}" PATH="${TEST_ROOT}/bin:/usr/bin:/bin" HOME="${TEST_ROOT}/home" TMPDIR="${scratch}" \
    bash "${SCRIPT}" "$@" --cluster-id abc --apply --cloudshell 2>&1)" || status=$?
  check "${name}: exit status 0 (got ${status})" "$([ "${status}" = "0" ]; echo $?)"
  check "${name}: no unbound variable" "$(case "${output}" in *"unbound variable"*) echo 1 ;; *) echo 0 ;; esac)"
  leftovers="$(find "${scratch}" -mindepth 1 | wc -l)"
  check "${name}: temporary policy directory removed (${leftovers} left)" "$([ "${leftovers}" = "0" ]; echo $?)"
}

STUB_MODE="new"
run_command bootstrap-iam bootstrap-iam --event-history-only
run_command create-trail create-trail
# FIX-01 item 8: a rerun keeps the existing boundary and roles (no create call).
STUB_MODE="existing"
run_command bootstrap-iam-rerun bootstrap-iam --event-history-only
# Phase 0 roles reuse the existing boundary; same trap and cleanup rules.
run_command phase0-iam phase0-iam --event-history-only

if [ "${FAILURES}" != "0" ]; then
  printf '%s check(s) failed\n' "${FAILURES}"
  exit 1
fi
printf 'all checks passed\n'
