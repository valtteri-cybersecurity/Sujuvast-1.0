#!/usr/bin/env bash
# The joint PostgreSQL regression run of the merged A+B+C integration branch.
#
# Run by the owner on the host (outside every agent sandbox), from the root of
# the worktree that has the merged branch checked out:
#
#   bash docs/dsql/live/pg_joint_run.sh --expect FULL_40_CHAR_SHA
#
# It refuses to start unless HEAD is exactly the expected commit, the tracked
# files are clean, no untracked file exists outside .claude/, and every test
# file that agent C requires is in the commit. It then runs the full suite and,
# separately, the leftovers audit against the worktree's own disposable test
# server, and writes everything to one log outside the repository: the commit,
# the worktree state, the commands, the results and the exit codes. A
# fingerprint of HEAD, the status and the content of every tracked and
# untracked file is taken before and after; any change during the run is a
# FAIL. Exit status 0 only if both runs passed and nothing changed.

set -u -o pipefail

if [ -n "${BASH_XTRACEFD:-}" ] || [[ "$-" == *x* ]]; then
  echo "STOP: xtrace is on" >&2
  exit 2
fi

# The test files that agent C requires (contract 7.5.1).
C_REQUIRED_TESTS=(
  tests/test_rate_limit_store.py
  tests/test_engine_guard.py
  tests/test_capacity_slot_occ.py
  tests/test_mfa_flow.py
  tests/test_account_lifecycle_repositories.py
  tests/test_lifecycle_privileges.py
  tests/test_postgres_permissions.py
  tests/test_auth_fresh_clock_attacks.py
  tests/test_auth_time_safety_tripwire.py
  tests/test_cleanup_row_budget.py
  tests/test_validator_catalog_sources.py
)

stop() {
  echo "STOP: $1" >&2
  exit 2
}

EXPECT=""
if [ "$#" -eq 2 ] && [ "$1" = "--expect" ]; then
  EXPECT="$2"
else
  stop "usage: bash docs/dsql/live/pg_joint_run.sh --expect FULL_40_CHAR_SHA"
fi
if [ "${#EXPECT}" -ne 40 ]; then
  stop "--expect needs the full 40-character commit id"
fi

ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || stop "not inside a git worktree"
if [ "$(pwd -P)" != "$(cd "${ROOT}" && pwd -P)" ]; then
  stop "run from the worktree root ${ROOT}"
fi

HEAD_SHA="$(git rev-parse HEAD)"
if [ "${HEAD_SHA}" != "${EXPECT}" ]; then
  stop "HEAD is ${HEAD_SHA}, expected ${EXPECT}"
fi

if [ -n "$(git status --porcelain=v1 --untracked-files=no)" ]; then
  stop "tracked files have changes"
fi

UNTRACKED_OUTSIDE=""
while IFS= read -r -d '' name; do
  case "${name}" in
    .claude/*) ;;
    *) UNTRACKED_OUTSIDE="${UNTRACKED_OUTSIDE} ${name}" ;;
  esac
done < <(git ls-files -z --others --exclude-standard)
if [ -n "${UNTRACKED_OUTSIDE}" ]; then
  stop "untracked files outside .claude/:${UNTRACKED_OUTSIDE}"
fi

for test_file in "${C_REQUIRED_TESTS[@]}"; do
  if ! git cat-file -e "HEAD:${test_file}" 2>/dev/null; then
    stop "agent C's required test ${test_file} is not in the commit"
  fi
done

PYTHON="${ROOT}/.venv/bin/python"
if [ ! -x "${PYTHON}" ]; then
  stop "the project virtual environment ${PYTHON} is missing"
fi

fingerprint() {
  # HEAD, the status and the content of every tracked and untracked file
  {
    git rev-parse HEAD
    git status --porcelain=v1 --untracked-files=all
    git ls-files -z | xargs -0 sha256sum
    git ls-files -z --others --exclude-standard | xargs -0 -r sha256sum
  } | sha256sum | cut -d' ' -f1
}

LOG_DIR="${HOME}/carelog-test-logs"
mkdir -p "${LOG_DIR}"
chmod 700 "${LOG_DIR}"
LOG="${LOG_DIR}/joint-pg-$(date -u +%Y%m%dT%H%M%SZ)-${HEAD_SHA:0:12}.log"
: > "${LOG}"
chmod 600 "${LOG}"

log() {
  echo "$1" | tee -a "${LOG}"
}

FULL_COMMAND=("${PYTHON}" -m devtools.carelog_test run)
AUDIT_COMMAND=("${PYTHON}" -m devtools.carelog_test run -- --audit-test-server-leftovers)

BEFORE="$(fingerprint)"
log "== joint PostgreSQL run"
log "started:      $(date -u +%Y-%m-%dT%H:%M:%SZ)"
log "worktree:     ${ROOT}"
log "branch:       $(git branch --show-current)"
log "commit:       ${HEAD_SHA}"
log "tracked:      clean"
log "untracked:    $(git ls-files --others --exclude-standard | wc -l) file(s), all under .claude/"
log "python:       $("${PYTHON}" --version 2>&1)"
log "pytest:       $("${PYTHON}" -m pytest --version 2>&1 | head -1)"
log "C's tests:    ${#C_REQUIRED_TESTS[@]} required files present in the commit"
log "fingerprint:  ${BEFORE}"
log "command 1:    ${FULL_COMMAND[*]}"
log "command 2:    ${AUDIT_COMMAND[*]}"

log "== run 1: full suite"
"${FULL_COMMAND[@]}" 2>&1 | tee -a "${LOG}"
FULL_EXIT="${PIPESTATUS[0]}"
log "run 1 exit:   ${FULL_EXIT}"

log "== run 2: leftovers audit (alone, after the suite)"
"${AUDIT_COMMAND[@]}" 2>&1 | tee -a "${LOG}"
AUDIT_EXIT="${PIPESTATUS[0]}"
log "run 2 exit:   ${AUDIT_EXIT}"

AFTER="$(fingerprint)"
log "fingerprint after: ${AFTER}"
if [ "${AFTER}" = "${BEFORE}" ]; then
  UNCHANGED="yes"
else
  UNCHANGED="no"
fi

log "== summary"
log "finished:     $(date -u +%Y-%m-%dT%H:%M:%SZ)"
log "commit:       ${HEAD_SHA}"
log "full suite:   exit ${FULL_EXIT}"
log "leftovers:    exit ${AUDIT_EXIT}"
log "unchanged:    ${UNCHANGED}"
if [ "${FULL_EXIT}" = "0" ] && [ "${AUDIT_EXIT}" = "0" ] && [ "${UNCHANGED}" = "yes" ]; then
  log "RESULT:       PASS"
  log "log:          ${LOG}"
  exit 0
fi
log "RESULT:       FAIL"
log "log:          ${LOG}"
exit 1
