#!/usr/bin/env bash
# The joint PostgreSQL regression run of the merged A+B+C integration branch.
#
# Run by the owner on the host (outside every agent sandbox), from the root of
# the worktree that has the merged branch checked out:
#
#   bash docs/dsql/live/pg_joint_run.sh --expect FULL_40_CHAR_SHA
#
# It refuses to start unless HEAD is exactly the expected commit, the tracked
# files are clean, no untracked file exists outside .claude/, every reviewed
# commit of agents B and C is an ancestor of HEAD (J1), and every test file that
# agent C requires is in the commit and collects at least one test (J2). It then runs the full suite and,
# separately, the leftovers audit against the worktree's own disposable test
# server, and writes everything to one log outside the repository: the commit,
# the worktree state, the commands, the results and the exit codes. A
# fingerprint of HEAD, the status and the content of every tracked and
# untracked file is taken before and after; any change during the run is a
# FAIL. The summary line of the full suite must show no skipped, deselected,
# xfailed, xpassed or error result (J3). Exit status 0 only if both runs
# passed, the summary is clean and nothing changed.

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

# J1: the reviewed commits that the merge must contain.
REQUIRED_COMMITS=(
  "b8ec62724d65c29d4d22f381dcc50e52c161dd25 B tip (PG run 13242 passed)"
  "3f9b7a94229378487796fee4f10a3d8033b6830d C F32"
  "aa901fbd3f2d699b4666ed7e0b29f934ac487531 C C6 login read"
  "6c606bbb75d78f9b10f33e127ea369aaad179156 C test server dsql-live-c"
  "c97a2026f3c9e7b6176727020784b4ec41bd2562 C F32"
  "5126822800b5e040dbb485b158a52907c5963152 C F36 matrix rows"
  "1a0b5890314200324e47bdb8f3474ec7d3525bfa C validator sources"
  "9e4ceabac6fa29c842455dd211dd08bfd4ad17d7 C S11 test and C tip"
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

for entry in "${REQUIRED_COMMITS[@]}"; do
  commit="${entry%% *}"
  if ! git merge-base --is-ancestor "${commit}" HEAD 2>/dev/null; then
    stop "reviewed commit ${entry} is not in HEAD"
  fi
done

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
# Only the audit itself: without the path and -k, pytest runs the whole suite again. It only
# reads the server and removes nothing, also after an interrupted earlier run.
AUDIT_TEST="test_no_test_databases_or_accounts_are_left_on_the_server"
AUDIT_COMMAND=("${PYTHON}" -m devtools.carelog_test run -- tests/test_parallel_isolation.py
  -k "${AUDIT_TEST}" --audit-test-server-leftovers)

# J2: every required file collects at least one test
COLLECT_COUNTS=""
for test_file in "${C_REQUIRED_TESTS[@]}"; do
  collected="$("${PYTHON}" -m devtools.carelog_test run -- --collect-only -q "${test_file}" 2>&1)" \
    || stop "collecting ${test_file} failed"
  count=0
  while IFS= read -r line; do
    case "${line}" in
      "${test_file}::"*) count=$((count + 1)) ;;
    esac
  done <<< "${collected}"
  if [ "${count}" -lt 1 ]; then
    stop "${test_file} collects no test"
  fi
  COLLECT_COUNTS="${COLLECT_COUNTS} $(basename "${test_file}" .py)=${count}"
done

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
log "commits:      ${#REQUIRED_COMMITS[@]} reviewed B and C commits are ancestors of HEAD"
for entry in "${REQUIRED_COMMITS[@]}"; do
  log "              ${entry}"
done
log "C's tests:    ${#C_REQUIRED_TESTS[@]} required files collected:${COLLECT_COUNTS}"
log "fingerprint:  ${BEFORE}"
log "command 1:    ${FULL_COMMAND[*]}"
log "command 2:    ${AUDIT_COMMAND[*]}"

log "== run 1: full suite"
RUN1_OUT="${LOG}.run1"
: > "${RUN1_OUT}"
chmod 600 "${RUN1_OUT}"
"${FULL_COMMAND[@]}" 2>&1 | tee -a "${LOG}" "${RUN1_OUT}"
FULL_EXIT="${PIPESTATUS[0]}"
log "run 1 exit:   ${FULL_EXIT}"

# J3: the last pytest summary line ("==== N passed in Ss ====")
SUMMARY=""
while IFS= read -r line; do
  case "${line}" in
    "="*" in "*"s"*"="*) SUMMARY="${line}" ;;
  esac
done < "${RUN1_OUT}"
rm -f "${RUN1_OUT}"
SUMMARY_CLEAN="yes"
if [ -z "${SUMMARY}" ]; then
  SUMMARY_CLEAN="no"
fi
# The one test that a normal run always deselects is the leftover audit (tests/conftest.py);
# run 2 runs it. Any other count of deselected tests still fails.
CHECKED_SUMMARY="${SUMMARY/, 1 deselected/}"
for word in skipped deselected xfailed xpassed error failed; do
  case "${CHECKED_SUMMARY}" in
    *"${word}"*) SUMMARY_CLEAN="no" ;;
  esac
done
log "run 1 summary: ${SUMMARY:-none found}"

log "== run 2: leftovers audit (alone, after the suite)"
AUDIT_OUT="${LOG}.run2"
: > "${AUDIT_OUT}"
chmod 600 "${AUDIT_OUT}"
"${AUDIT_COMMAND[@]}" 2>&1 | tee -a "${LOG}" "${AUDIT_OUT}"
AUDIT_EXIT="${PIPESTATUS[0]}"
log "run 2 exit:   ${AUDIT_EXIT}"

# The audit must really have run: exactly one passed test
AUDIT_RAN="no"
while IFS= read -r line; do
  case "${line}" in
    "="*" 1 passed"*) AUDIT_RAN="yes" ;;
  esac
done < "${AUDIT_OUT}"
rm -f "${AUDIT_OUT}"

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
log "full suite:   exit ${FULL_EXIT}, summary clean: ${SUMMARY_CLEAN}"
log "leftovers:    exit ${AUDIT_EXIT}, audit ran: ${AUDIT_RAN}"
log "unchanged:    ${UNCHANGED}"
if [ "${FULL_EXIT}" = "0" ] && [ "${SUMMARY_CLEAN}" = "yes" ] && [ "${AUDIT_EXIT}" = "0" ] && [ "${AUDIT_RAN}" = "yes" ] && [ "${UNCHANGED}" = "yes" ]; then
  log "RESULT:       PASS"
  log "log:          ${LOG}"
  exit 0
fi
log "RESULT:       FAIL"
log "log:          ${LOG}"
exit 1
