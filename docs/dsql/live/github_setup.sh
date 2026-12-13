#!/usr/bin/env bash
# DSQL-AUTO-01R: one-time GitHub checks and branch protection, run by the owner
# with an authenticated gh on the workstation (never by an agent).
#
#   bash docs/dsql/live/github_setup.sh check
#       read only: plan, visibility, protection of main and development
#   bash docs/dsql/live/github_setup.sh protect [--apply]
#       main and development: pull request required (0 approvals),
#       admins included, no force push, no deletion, and the required status
#       checks REQUIRED_CHECKS (added to any existing ones); existing reviews
#       and other settings are kept. Dry run without --apply.
#
# No token is read, printed or stored by this script; gh uses its own login.
set -euo pipefail
case $- in *x*) echo "STOP: do not run with xtrace" >&2; exit 2 ;; esac

REPOSITORY="valtteri-cybersecurity/CareLog"
BRANCHES=(main development)
# Job names of ci.yml and cloud-checks.yml; they run on every pull request to
# main and development. frontend-ci.yml is path filtered and not required.
REQUIRED_CHECKS=("Python 3.12 / PostgreSQL 16" "Infrastructure policy and gate checks")
COMMAND="${1:-}"
APPLY="no"
# Global on purpose: the EXIT trap runs after the function has returned.
WORK_DIR=""
if [ "${2:-}" = "--apply" ]; then APPLY="yes"; fi

remove_work_dir() {
  if [ -n "${WORK_DIR}" ]; then rm -rf "${WORK_DIR}"; WORK_DIR=""; fi
}

fail() { printf 'STOP: %s\n' "$*" >&2; exit 2; }
result() { printf '%-14s %-6s %s\n' "$1" "$2" "$3"; }

protection_state() {
  # $1 branch. Prints "none", "unavailable" or "present"; the JSON goes to $2.
  local output status=0
  output="$(gh api "repos/${REPOSITORY}/branches/$1/protection" 2>&1)" || status=$?
  if [ "${status}" = "0" ]; then
    printf '%s' "${output}" > "$2"
    echo "present"
    return 0
  fi
  case "${output}" in
    *"Branch not protected"*) echo "none" ;;
    *"Upgrade to GitHub Pro"*|*"upgrade"*) echo "unavailable" ;;
    *) fail "cannot read the protection of $1" ;;
  esac
}

merged_protection() {
  # stdin: the current protection JSON or nothing; prints the PUT body that
  # keeps every existing setting and adds the DSQL-AUTO-01R minimum.
  python3 -I -c '
import json
import sys
required = sys.argv[1:]
text = sys.stdin.read()
current = {}
if text.strip() != "":
    current = json.loads(text)


def enabled(name):
    value = current.get(name)
    if isinstance(value, dict) and value.get("enabled") is True:
        return True
    return False


contexts = []
strict = False
existing_checks = current.get("required_status_checks")
if isinstance(existing_checks, dict):
    strict = existing_checks.get("strict") is True
    existing_contexts = existing_checks.get("contexts")
    if isinstance(existing_contexts, list):
        for context in existing_contexts:
            contexts.append(context)
for context in required:
    if context not in contexts:
        contexts.append(context)
checks = {"strict": strict, "contexts": contexts}
reviews = {"required_approving_review_count": 0}
existing_reviews = current.get("required_pull_request_reviews")
if isinstance(existing_reviews, dict):
    count = existing_reviews.get("required_approving_review_count")
    if isinstance(count, int) and not isinstance(count, bool):
        reviews["required_approving_review_count"] = count
    reviews["dismiss_stale_reviews"] = existing_reviews.get("dismiss_stale_reviews") is True
    reviews["require_code_owner_reviews"] = existing_reviews.get("require_code_owner_reviews") is True
body = {
    "required_status_checks": checks,
    "enforce_admins": True,
    "required_pull_request_reviews": reviews,
    "restrictions": None,
    "required_linear_history": enabled("required_linear_history"),
    "allow_force_pushes": False,
    "allow_deletions": False,
    "required_conversation_resolution": enabled("required_conversation_resolution"),
    "lock_branch": enabled("lock_branch"),
}
print(json.dumps(body, sort_keys=True))
' "${REQUIRED_CHECKS[@]}"
}

verify_protection() {
  # $1 protection JSON read back: every DSQL-AUTO-01R rule must hold.
  python3 -I -c '
import json
import sys
p = json.load(open(sys.argv[1]))
required = sys.argv[2:]
ok = True
if not (isinstance(p.get("enforce_admins"), dict) and p["enforce_admins"].get("enabled") is True):
    ok = False
for name in ("allow_force_pushes", "allow_deletions"):
    value = p.get(name)
    if isinstance(value, dict) and value.get("enabled") is True:
        ok = False
if "required_pull_request_reviews" not in p:
    ok = False
checks = p.get("required_status_checks")
contexts = []
if isinstance(checks, dict) and isinstance(checks.get("contexts"), list):
    contexts = checks["contexts"]
for context in required:
    if context not in contexts:
        ok = False
if not ok:
    sys.exit(1)
' "$1" "${REQUIRED_CHECKS[@]}"
}

cmd_check() {
  local branch state failed="no"
  result "PLAN" "info" "$(gh api user --jq .plan.name)"
  result "VISIBILITY" "info" "$(gh api "repos/${REPOSITORY}" --jq .visibility)"
  WORK_DIR="$(mktemp -d)"
  trap remove_work_dir EXIT
  for branch in "${BRANCHES[@]}"; do
    state="$(protection_state "${branch}" "${WORK_DIR}/${branch}.json")"
    if [ "${state}" = "present" ]; then
      result "PROTECTION" "info" "${branch}: $(python3 -I -c '
import json
import sys
p = json.load(open(sys.argv[1]))
parts = []
for name in ("enforce_admins", "allow_force_pushes", "allow_deletions"):
    value = p.get(name)
    if isinstance(value, dict):
        parts.append(name + "=" + str(value.get("enabled")))
parts.append("pull_request=" + str("required_pull_request_reviews" in p))
checks = p.get("required_status_checks")
contexts = []
if isinstance(checks, dict) and isinstance(checks.get("contexts"), list):
    contexts = checks["contexts"]
parts.append("required_checks=" + json.dumps(contexts))
print(" ".join(parts))
' "${WORK_DIR}/${branch}.json")"
      if verify_protection "${WORK_DIR}/${branch}.json"; then
        result "VERIFY" "PASS" "${branch}: pull request, admins, no force push or deletion, required checks"
      else
        result "VERIFY" "FAIL" "${branch}: run protect --apply"
        failed="yes"
      fi
    else
      result "PROTECTION" "info" "${branch}: ${state}"
      result "VERIFY" "FAIL" "${branch}: not protected"
      failed="yes"
    fi
  done
  if [ "${failed}" = "yes" ]; then exit 1; fi
}

cmd_protect() {
  local branch state body
  WORK_DIR="$(mktemp -d)"
  trap remove_work_dir EXIT
  for branch in "${BRANCHES[@]}"; do
    state="$(protection_state "${branch}" "${WORK_DIR}/${branch}.json")"
    if [ "${state}" = "unavailable" ]; then
      fail "branch protection is not available for this private repository on the current plan"
    fi
    if [ "${state}" = "present" ]; then
      body="$(merged_protection < "${WORK_DIR}/${branch}.json")"
    else
      body="$(printf '' | merged_protection)"
    fi
    result "PLAN" "info" "${branch}: ${body}"
    if [ "${APPLY}" = "yes" ]; then
      printf '%s' "${body}" | gh api -X PUT "repos/${REPOSITORY}/branches/${branch}/protection" --input - >/dev/null
      state="$(protection_state "${branch}" "${WORK_DIR}/${branch}.after.json")"
      if [ "${state}" != "present" ]; then fail "${branch} is not protected after the change"; fi
      verify_protection "${WORK_DIR}/${branch}.after.json" || fail "${branch}: the protection read back is incomplete"
      result "PROTECT" "PASS" "${branch}"
    fi
  done
  if [ "${APPLY}" != "yes" ]; then
    echo "DRY RUN: nothing was changed. Run again with --apply."
  fi
  return 0
}

case "${COMMAND}" in
  check) cmd_check ;;
  protect) cmd_protect ;;
  *) fail "usage: github_setup.sh check | protect [--apply]" ;;
esac
