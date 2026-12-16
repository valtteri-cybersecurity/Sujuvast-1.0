#!/usr/bin/env bash
# RECEIPT-06: the joint run of Kuittivarasto (backend and frontend) on the host.
# Modelled on docs/dsql/live/pg_joint_run.sh.
#
# Run by the owner on the host (outside every agent sandbox), from the root of the
# worktree CareLog-DSQL-LIVE-C with feature/receipt-storage checked out:
#
#   bash docs/receipts/receipt_joint_run.sh --expect FULL_40_CHAR_SHA
#
# It refuses to start unless HEAD is exactly the expected commit, the tracked files are
# clean, no untracked file exists outside .claude/, every reviewed receipt commit is an
# ancestor of HEAD (J1), every receipt test file is in the commit and collects at least one
# test (J2), the project virtual environment and the frontend dependencies exist. It then
# runs, against the worktree's own disposable test server (dsql-live-c, 5438):
#
#   run 1  the full backend suite (it contains every receipt PostgreSQL test)
#   run 2  the leftovers audit, alone, after the suite
#   run 3  frontend lint
#   run 4  frontend typecheck
#   run 5  the whole frontend unit suite
#   run 6  the Playwright receipt and GUI-031 tests
#
# and writes one log outside the repository: the commit, the worktree state, the commands,
# the results and every exit code. A fingerprint of HEAD, the status and the content of every
# tracked and untracked (not ignored) file is taken before and after; any change is a FAIL.
# The backend summary line must show no skipped, deselected, xfailed, xpassed, error or failed
# result (J3). Exit status 0 only if every run passed, the summary is clean and nothing
# changed. Nothing is installed, pushed or sent anywhere.

set -u -o pipefail

if [ -n "${BASH_XTRACEFD:-}" ] || [[ "$-" == *x* ]]; then
  echo "STOP: xtrace is on" >&2
  exit 2
fi

# J2: the receipt test files (backend and frontend)
RECEIPT_BACKEND_TESTS=(
  tests/test_receipt_migration.py
  tests/test_receipts_service.py
  tests/api/test_receipts_api_postgres.py
  tests/api/test_receipts_api.py
  tests/test_receipt_dsql_steps.py
  tests/test_chunked_aead.py
  tests/test_receipt_files.py
  tests/test_receipt_storage.py
  tests/test_receipt_details.py
  tests/security/test_receipt_file_envelope.py
  tests/security/test_receipt_protection.py
  tests/security/test_receipt_rate_limit.py
)
RECEIPT_FRONTEND_TESTS=(
  CareLog-GUI/tests/unit/receiptRules.test.ts
  CareLog-GUI/tests/unit/receiptApi.test.ts
  CareLog-GUI/tests/unit/receiptSaving.test.ts
  CareLog-GUI/tests/unit/ReceiptsPage.test.tsx
  CareLog-GUI/tests/unit/VisitModes.test.tsx
  CareLog-GUI/tests/unit/VisitRoutes.test.tsx
  CareLog-GUI/tests/e2e/receipts.spec.ts
)

# J1: the reviewed receipt commits that HEAD must contain
REQUIRED_COMMITS=(
  "63610e748805e9d65ddb80f99124ba078838afa2 RECEIPT-03 routes"
  "2264a6b3eb554c4753fc7078baa934bfdacdf3d3 R7 counters-only rate limits"
  "0ceb153b02daf22018e573ff87da975fa71f2ca7 RECEIPT-04 frontend"
  "7dbf142ab012b015841a6536ce6fc6669b466849 RECEIPT-05 visit receipts"
  "89a0336053ece3c5accd6ac1d3a3fdcc282cbe18 RECEIPT-BE-FIX-01 (PG 152 passed)"
  "5102dba03eebd4b2f4abba358199d7510a45a58b API-level PG test"
  "c9ea74cdd8c190880a9232b2e5b8451f1d7965bb L4 replay conflict"
)

stop() {
  echo "STOP: $1" >&2
  exit 2
}

EXPECT=""
if [ "$#" -eq 2 ] && [ "$1" = "--expect" ]; then
  EXPECT="$2"
else
  stop "usage: bash docs/receipts/receipt_joint_run.sh --expect FULL_40_CHAR_SHA"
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
if [ "$(git branch --show-current)" != "feature/receipt-storage" ]; then
  stop "the branch is not feature/receipt-storage"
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

for test_file in "${RECEIPT_BACKEND_TESTS[@]}" "${RECEIPT_FRONTEND_TESTS[@]}"; do
  if ! git cat-file -e "HEAD:${test_file}" 2>/dev/null; then
    stop "receipt test ${test_file} is not in the commit"
  fi
done

PYTHON="${ROOT}/.venv/bin/python"
if [ ! -x "${PYTHON}" ]; then
  stop "the project virtual environment ${PYTHON} is missing"
fi
GUI="${ROOT}/CareLog-GUI"
if [ ! -x "${GUI}/node_modules/.bin/vitest" ] || [ ! -x "${GUI}/node_modules/.bin/playwright" ]; then
  stop "the frontend dependencies are missing (npm ci --ignore-scripts in CareLog-GUI first)"
fi
command -v npm >/dev/null 2>&1 || stop "npm is not on PATH"

fingerprint() {
  # HEAD, the status and the content of every tracked and untracked (not ignored) file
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
LOG="${LOG_DIR}/receipt-joint-$(date -u +%Y%m%dT%H%M%SZ)-${HEAD_SHA:0:12}.log"
: > "${LOG}"
chmod 600 "${LOG}"

log() {
  echo "$1" | tee -a "${LOG}"
}

# J2: every receipt backend file collects at least one test (counts go to the log)
COLLECT_COUNTS=""
for test_file in "${RECEIPT_BACKEND_TESTS[@]}"; do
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
log "== receipt joint run (RECEIPT-06)"
log "started:      $(date -u +%Y-%m-%dT%H:%M:%SZ)"
log "worktree:     ${ROOT}"
log "branch:       $(git branch --show-current)"
log "commit:       ${HEAD_SHA}"
log "tracked:      clean"
log "untracked:    $(git ls-files --others --exclude-standard | wc -l) file(s), all under .claude/"
log "python:       $("${PYTHON}" --version 2>&1)"
log "pytest:       $("${PYTHON}" -m pytest --version 2>&1 | head -1)"
log "node:         $(node --version 2>&1)"
log "npm:          $(npm --version 2>&1)"
log "commits:      ${#REQUIRED_COMMITS[@]} reviewed receipt commits are ancestors of HEAD"
for entry in "${REQUIRED_COMMITS[@]}"; do
  log "              ${entry}"
done
log "receipt PG and offline files collected:${COLLECT_COUNTS}"
log "fingerprint:  ${BEFORE}"

log "== run 1: full backend suite"
RUN1_OUT="${LOG}.run1"
: > "${RUN1_OUT}"
chmod 600 "${RUN1_OUT}"
"${PYTHON}" -m devtools.carelog_test run 2>&1 | tee -a "${LOG}" "${RUN1_OUT}"
RUN1_EXIT="${PIPESTATUS[0]}"
log "run 1 exit:   ${RUN1_EXIT}"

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
for word in skipped deselected xfailed xpassed error failed; do
  case "${SUMMARY}" in
    *"${word}"*) SUMMARY_CLEAN="no" ;;
  esac
done
log "run 1 summary: ${SUMMARY:-none found}"

log "== run 2: leftovers audit (alone, after the suite)"
"${PYTHON}" -m devtools.carelog_test run -- --audit-test-server-leftovers 2>&1 | tee -a "${LOG}"
RUN2_EXIT="${PIPESTATUS[0]}"
log "run 2 exit:   ${RUN2_EXIT}"

log "== run 3: frontend lint"
(cd "${GUI}" && npm run lint) 2>&1 | tee -a "${LOG}"
RUN3_EXIT="${PIPESTATUS[0]}"
log "run 3 exit:   ${RUN3_EXIT}"

log "== run 4: frontend typecheck"
(cd "${GUI}" && npm run typecheck) 2>&1 | tee -a "${LOG}"
RUN4_EXIT="${PIPESTATUS[0]}"
log "run 4 exit:   ${RUN4_EXIT}"

log "== run 5: frontend unit suite"
(cd "${GUI}" && npm test) 2>&1 | tee -a "${LOG}"
RUN5_EXIT="${PIPESTATUS[0]}"
log "run 5 exit:   ${RUN5_EXIT}"

log "== run 6: Playwright receipts and GUI-031"
(cd "${GUI}" && ./node_modules/.bin/playwright test tests/e2e/receipts.spec.ts tests/e2e/gui031.spec.ts) 2>&1 | tee -a "${LOG}"
RUN6_EXIT="${PIPESTATUS[0]}"
log "run 6 exit:   ${RUN6_EXIT}"

AFTER="$(fingerprint)"
log "fingerprint after: ${AFTER}"
UNCHANGED="no"
if [ "${AFTER}" = "${BEFORE}" ]; then
  UNCHANGED="yes"
fi

log "== summary"
log "finished:     $(date -u +%Y-%m-%dT%H:%M:%SZ)"
log "commit:       ${HEAD_SHA}"
log "backend:      exit ${RUN1_EXIT}, summary clean: ${SUMMARY_CLEAN}"
log "leftovers:    exit ${RUN2_EXIT}"
log "lint:         exit ${RUN3_EXIT}"
log "typecheck:    exit ${RUN4_EXIT}"
log "unit:         exit ${RUN5_EXIT}"
log "e2e:          exit ${RUN6_EXIT}"
log "unchanged:    ${UNCHANGED}"
if [ "${RUN1_EXIT}" = "0" ] && [ "${SUMMARY_CLEAN}" = "yes" ] && [ "${RUN2_EXIT}" = "0" ] \
  && [ "${RUN3_EXIT}" = "0" ] && [ "${RUN4_EXIT}" = "0" ] && [ "${RUN5_EXIT}" = "0" ] \
  && [ "${RUN6_EXIT}" = "0" ] && [ "${UNCHANGED}" = "yes" ]; then
  log "RESULT:       PASS"
  log "log:          ${LOG}"
  exit 0
fi
log "RESULT:       FAIL"
log "log:          ${LOG}"
exit 1
